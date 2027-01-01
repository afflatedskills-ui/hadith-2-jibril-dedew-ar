#!/usr/bin/env python3
"""Playwright verification and 4x CPU benchmark for viewport-first progressive card updates.

Verifies:
1. Per-card `.segment-card.show-notes` visibility toggling (while keeping `body.show-notes`
   as a state flag) and `contain: layout style` / `content-visibility: visible`.
2. Desktop (1280x800) and mobile (390x844) 4x CPU throttling 5-run median first-frame
   latency:
   - `notes_off_to_on` < 80 ms
   - `vowels_std_to_full` < 50 ms
   - All 16 cards converge with all 82 `.visual-note` spans visible and all 795 `.word`
     spans matching full vowels.
3. Rapid double-click and triple-click cancellation on `#toggle-notes` and `#toggle-vowels`
   leaves all 16 cards in the final requested state with 0 duplicate `.visual-note` spans
   and 0 uncaught page errors.
4. Synchronous flush for `#chunk-10` via chunk pill click (`playChunk` / `setActiveSegment`)
   immediately after toggling notes or vowels.
5. Synchronous flush of all 16 cards on `window.dispatchEvent(new Event('beforeprint'))`.

Usage:
  python3 tests/verify_progressive_card_updates.py
  python3 tests/verify_progressive_card_updates.py --screenshots-dir /tmp
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from verify_segment_card_containment import start_static_server

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_CARDS = 16
EXPECTED_NOTES = 82
EXPECTED_WORDS = 795


def run_functional_checks(browser, url: str, screenshots_dir: Path | None) -> list[str]:
    failures: list[str] = []
    page_errors: list[str] = []
    vowels_data = json.loads((REPO_ROOT / "data" / "transcript-vowels.json").read_text("utf-8"))

    context = browser.new_context(
        viewport={"width": 1280, "height": 800},
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.goto(url, wait_until="networkidle")
    page.wait_for_selector("#chunk-15")

    # 1. Rapid double-click on #toggle-notes (after warm load)
    page.click("#toggle-notes")
    page.wait_for_function(
        f"() => document.querySelectorAll('.segment-card.show-notes').length === {EXPECTED_CARDS}",
        timeout=5000,
    )
    # Rapid off -> on -> off
    page.evaluate(
        """() => {
          const btn = document.getElementById('toggle-notes');
          btn.click();
          btn.click();
          btn.click();
        }"""
    )
    page.wait_for_function(
        "() => !document.body.classList.contains('show-notes') && document.querySelectorAll('.segment-card.show-notes').length === 0",
        timeout=5000,
    )
    note_state_after_rapid = page.evaluate(
        """() => ({
          totalNotes: document.querySelectorAll('.visual-note').length,
          visibleNotes: Array.from(document.querySelectorAll('.visual-note'))
            .filter(el => getComputedStyle(el).display !== 'none').length,
          shownCards: document.querySelectorAll('.segment-card.show-notes').length,
          bodyFlag: document.body.classList.contains('show-notes'),
        })"""
    )
    if note_state_after_rapid["totalNotes"] != EXPECTED_NOTES:
        failures.append(f"Expected {EXPECTED_NOTES} notes after rapid toggle, got {note_state_after_rapid}")
    if note_state_after_rapid["visibleNotes"] != 0 or note_state_after_rapid["shownCards"] != 0:
        failures.append(f"Expected 0 visible notes/cards after rapid toggle off, got {note_state_after_rapid}")

    # 2. Rapid double-click on #toggle-vowels (after warm load)
    page.click("#toggle-vowels")
    page.wait_for_function(
        "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
        timeout=5000,
    )
    page.wait_for_timeout(300)
    page.evaluate(
        """() => {
          const btn = document.getElementById('toggle-vowels');
          btn.click(); // off
          btn.click(); // on
        }"""
    )
    page.wait_for_timeout(350)
    all_words_full = page.evaluate("() => Array.from(document.querySelectorAll('.word')).map(el => el.textContent)")
    if len(all_words_full) != EXPECTED_WORDS:
        failures.append(f"Expected {EXPECTED_WORDS} words, got {len(all_words_full)}")
    elif all_words_full != vowels_data:
        mismatches = sum(1 for a, b in zip(all_words_full, vowels_data) if a != b)
        failures.append(f"Expected all {EXPECTED_WORDS} words to converge to full vowels after rapid toggle, {mismatches} mismatched")

    # Reset to standard vowels + notes off for flush tests
    page.click("#toggle-vowels")
    page.wait_for_timeout(350)

    # 3. Synchronous flush of #chunk-10 when jumping via chunk pill right after toggling notes + vowels
    page.evaluate("() => { document.getElementById('audio-el').muted = true; }")
    jump_flush = page.evaluate(
        """() => {
          document.getElementById('toggle-notes').click();
          document.getElementById('toggle-vowels').click();
          // Immediately click chunk-10 pill before background frames run
          const pills = document.querySelectorAll('.chunk-pill');
          pills[10].click();
          const card10 = document.getElementById('chunk-10');
          const firstWord10 = card10.querySelector('.word');
          const firstNote10 = card10.querySelector('.visual-note');
          return {
            hasShowNotes: card10.classList.contains('show-notes'),
            noteDisplay: firstNote10 ? getComputedStyle(firstNote10).display : null,
            firstWordIdx: Number(firstWord10.dataset.widx),
            firstWordText: firstWord10.textContent,
          };
        }"""
    )
    if not jump_flush["hasShowNotes"] or jump_flush["noteDisplay"] == "none":
        failures.append(f"Expected #chunk-10 notes flushed synchronously on chunk pill jump, got {jump_flush}")
    expected_word_10 = vowels_data[jump_flush["firstWordIdx"]]
    if jump_flush["firstWordText"] != expected_word_10:
        failures.append(
            f"Expected #chunk-10 vowels flushed synchronously on chunk pill jump "
            f"(want {expected_word_10!r}, got {jump_flush['firstWordText']!r})"
        )

    # Pause audio and scroll back to top
    page.evaluate("() => { document.getElementById('audio-el').pause(); window.scrollTo(0, 0); }")
    page.wait_for_timeout(350)

    # 4. Synchronous flush of all 16 cards on beforeprint right after toggling
    print_flush = page.evaluate(
        """() => {
          document.getElementById('toggle-notes').click(); // off
          document.getElementById('toggle-vowels').click(); // std
          window.dispatchEvent(new Event('beforeprint'));
          const shownOff = document.querySelectorAll('.segment-card.show-notes').length;

          document.getElementById('toggle-notes').click(); // on
          document.getElementById('toggle-vowels').click(); // full
          window.dispatchEvent(new Event('beforeprint'));
          const shownOn = document.querySelectorAll('.segment-card.show-notes').length;
          const visibleNotes = Array.from(document.querySelectorAll('.visual-note'))
            .filter(el => getComputedStyle(el).display !== 'none').length;
          const lastWord = document.querySelector('#chunk-15 .word');
          return {
            shownOff,
            shownOn,
            visibleNotes,
            lastWordIdx: Number(lastWord.dataset.widx),
            lastWordText: lastWord.textContent,
          };
        }"""
    )
    if print_flush["shownOff"] != 0:
        failures.append(f"Expected beforeprint to flush all 16 cards off, got {print_flush}")
    if print_flush["shownOn"] != EXPECTED_CARDS or print_flush["visibleNotes"] != EXPECTED_NOTES:
        failures.append(f"Expected beforeprint to flush all 16 cards & 82 notes on, got {print_flush}")
    if print_flush["lastWordText"] != vowels_data[print_flush["lastWordIdx"]]:
        failures.append(f"Expected beforeprint to flush #chunk-15 full vowels, got {print_flush}")

    if screenshots_dir:
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_timeout(150)
        page.screenshot(path=str(screenshots_dir / "progressive-01-desktop-notes-vowels.png"))

    context.close()

    # Mobile screenshot with notes + full vowels enabled
    if screenshots_dir:
        m_ctx = browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
        m_page = m_ctx.new_page()
        m_page.on("pageerror", lambda err: page_errors.append(str(err)))
        m_page.goto(url, wait_until="networkidle")
        m_page.wait_for_selector("#chunk-15")
        m_page.click("#toggle-notes")
        m_page.click("#toggle-vowels")
        m_page.wait_for_function(
            f"() => document.querySelectorAll('.segment-card.show-notes').length === {EXPECTED_CARDS} "
            "&& document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
            timeout=5000,
        )
        m_page.wait_for_timeout(150)
        m_page.screenshot(path=str(screenshots_dir / "progressive-02-mobile-notes-vowels.png"))
        m_ctx.close()

    for err in page_errors:
        failures.append(f"Uncaught pageerror: {err}")

    return failures


def run_throttled_benchmark(browser, url: str, runs: int = 5) -> tuple[dict, list[str]]:
    failures: list[str] = []
    results = {}

    for label, vp in [("desktop", {"width": 1280, "height": 800}), ("mobile", {"width": 390, "height": 844})]:
        notes_first, vowels_first = [], []
        notes_conv, vowels_conv = [], []
        notes_bg, vowels_bg = [], []

        for _ in range(runs):
            ctx = browser.new_context(viewport=vp, reduced_motion="reduce")
            page = ctx.new_page()
            cdp = ctx.new_cdp_session(page)
            cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
            page.goto(url, wait_until="load")
            page.wait_for_selector("#chunk-15")

            # Warm vowels cache
            page.click("#toggle-vowels")
            page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
                timeout=10000,
            )
            page.wait_for_timeout(350)
            page.click("#toggle-vowels")
            page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Standard'",
                timeout=10000,
            )
            page.wait_for_timeout(350)

            v_res = page.evaluate(
                """() => new Promise(resolve => {
                  const btn = document.getElementById('toggle-vowels');
                  const t0 = performance.now();
                  let firstFrame = 0, prev = t0, maxBg = 0, frames = 0;
                  btn.click();
                  function step() {
                    const now = performance.now();
                    frames++;
                    if (frames === 2) firstFrame = now - t0;
                    else if (frames > 2) maxBg = Math.max(maxBg, now - prev);
                    prev = now;
                    if (frames >= 12) {
                      resolve({
                        firstFrame: +(firstFrame.toFixed(1)),
                        total: +((now - t0).toFixed(1)),
                        maxBg: +(maxBg.toFixed(1)),
                      });
                      return;
                    }
                    requestAnimationFrame(step);
                  }
                  requestAnimationFrame(step);
                })"""
            )
            vowels_first.append(v_res["firstFrame"])
            vowels_conv.append(v_res["total"])
            vowels_bg.append(v_res["maxBg"])

            # Warm notes cache
            page.click("#toggle-notes")
            page.wait_for_function(
                f"() => document.querySelectorAll('.segment-card.show-notes').length === {EXPECTED_CARDS}",
                timeout=10000,
            )
            page.click("#toggle-notes")
            page.wait_for_function(
                "() => document.querySelectorAll('.segment-card.show-notes').length === 0",
                timeout=10000,
            )
            page.wait_for_timeout(200)

            n_res = page.evaluate(
                f"""() => new Promise(resolve => {{
                  const btn = document.getElementById('toggle-notes');
                  const t0 = performance.now();
                  let firstFrame = 0, prev = t0, maxBg = 0, frames = 0;
                  btn.click();
                  function step() {{
                    const now = performance.now();
                    frames++;
                    if (frames === 2) firstFrame = now - t0;
                    else if (frames > 2) maxBg = Math.max(maxBg, now - prev);
                    prev = now;
                    const shown = document.querySelectorAll('.segment-card.show-notes').length;
                    if (shown === {EXPECTED_CARDS} && frames >= 2) {{
                      resolve({{
                        firstFrame: +(firstFrame.toFixed(1)),
                        total: +((now - t0).toFixed(1)),
                        maxBg: +(maxBg.toFixed(1)),
                      }});
                      return;
                    }}
                    requestAnimationFrame(step);
                  }}
                  requestAnimationFrame(step);
                }})"""
            )
            notes_first.append(n_res["firstFrame"])
            notes_conv.append(n_res["total"])
            notes_bg.append(n_res["maxBg"])
            ctx.close()

        v_med = round(statistics.median(vowels_first), 1)
        n_med = round(statistics.median(notes_first), 1)
        v_conv_med = round(statistics.median(vowels_conv), 1)
        n_conv_med = round(statistics.median(notes_conv), 1)
        v_bg_med = round(statistics.median(vowels_bg), 1)
        n_bg_med = round(statistics.median(notes_bg), 1)

        results[label] = {
            "vowels_std_to_full": {
                "first_frame_median_ms": v_med,
                "runs_ms": vowels_first,
                "convergence_median_ms": v_conv_med,
                "max_bg_frame_median_ms": v_bg_med,
            },
            "notes_off_to_on": {
                "first_frame_median_ms": n_med,
                "runs_ms": notes_first,
                "convergence_median_ms": n_conv_med,
                "max_bg_frame_median_ms": n_bg_med,
            },
        }

        if n_med >= 80.0:
            failures.append(f"[{label}] notes_off_to_on median {n_med}ms >= 80ms target")
        if v_med >= 50.0:
            failures.append(f"[{label}] vowels_std_to_full median {v_med}ms >= 50ms target")
        if n_conv_med > 300.0:
            failures.append(f"[{label}] notes_off_to_on convergence median {n_conv_med}ms > 300ms target")
        if v_conv_med > 300.0:
            failures.append(f"[{label}] vowels_std_to_full convergence median {v_conv_med}ms > 300ms target")
        if n_bg_med > 50.0:
            failures.append(f"[{label}] notes_off_to_on max background frame median {n_bg_med}ms > 50ms target")
        if v_bg_med > 50.0:
            failures.append(f"[{label}] vowels_std_to_full max background frame median {v_bg_med}ms > 50ms target")

    return results, failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--screenshots-dir", type=Path, default=None)
    args = parser.parse_args()

    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    failures: list[str] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            failures.extend(run_functional_checks(browser, url, args.screenshots_dir))
            bench, bench_failures = run_throttled_benchmark(browser, url, runs=args.runs)
            failures.extend(bench_failures)
            print("PROGRESSIVE_4X_CPU_BENCHMARK:", json.dumps(bench, indent=2))
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    if failures:
        print("FAILURES:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("PASS: Viewport-first progressive card updates verified across desktop and mobile.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
