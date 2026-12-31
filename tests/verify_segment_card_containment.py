#!/usr/bin/env python3
"""
Playwright regression test and 4x CPU CDP benchmark for `.segment-card`
CSS `contain: layout style` (replacing `content-visibility: auto`).

Verifies:
1. `.segment-card` computes `content-visibility: visible` and
   `contain: layout style` (without paint containment or intrinsic-size skipping).
2. CDP `Accessibility.getFullAXTree` at `scrollY=0` exposes all 16 populated
   `<article>` nodes (0 empty articles), 73 buttons, 19 links, and full
   `StaticText` counts on both desktop (1280x800) and mobile (390x844).
3. `@container transcript (inline-size > 38rem)` padding (`1.25rem 1.45rem`)
   stays intact at 1280x800 and falls back to `1rem 1.05rem` at 390x844.
4. `scrollIntoView` to `#chunk-10` lands inside the viewport with rendered
   dimensions and content, and `.segment-card.is-active` retains its active
   border and inline-start accent.
5. Optional `--benchmark` / `--benchmark-only` mode measures median initial
   render and `#toggle-theme`, `#toggle-vowels`, `#toggle-notes`, `#toggle-loop`
   latencies over 5 runs at 4x CPU throttling (1280x800).

Usage:
  python3 tests/verify_segment_card_containment.py
  python3 tests/verify_segment_card_containment.py --benchmark
  python3 tests/verify_segment_card_containment.py --screenshots-dir /tmp
"""

import argparse
import functools
import http.server
import json
import math
import os
import socketserver
import statistics
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent


class QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def copyfile(self, source, outputfile):
        try:
            super().copyfile(source, outputfile)
        except (BrokenPipeError, ConnectionResetError):
            pass


class ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_static_server(directory: Path):
    handler = functools.partial(QuietHTTPRequestHandler, directory=str(directory))
    httpd = ThreadingTCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


def check_ax_tree_at_top(
    context,
    page,
    viewport_label: str,
    expected_static_text: int,
    failures: list[str],
) -> None:
    scroll_y = page.evaluate("() => window.scrollY")
    if scroll_y != 0:
        failures.append(f"[{viewport_label}] Expected scrollY=0 before AXTree capture, got {scroll_y}")

    cdp = context.new_cdp_session(page)
    try:
        tree = cdp.send("Accessibility.getFullAXTree")
    finally:
        cdp.detach()

    nodes = tree.get("nodes", [])
    articles = [
        n for n in nodes
        if (n.get("role") or {}).get("value") == "article" and not n.get("ignored")
    ]
    empty_articles = [n for n in articles if not n.get("childIds")]
    buttons = [
        n for n in nodes
        if (n.get("role") or {}).get("value") == "button" and not n.get("ignored")
    ]
    links = [
        n for n in nodes
        if (n.get("role") or {}).get("value") == "link" and not n.get("ignored")
    ]
    static_texts = [
        n for n in nodes
        if (n.get("role") or {}).get("value") == "StaticText" and not n.get("ignored")
    ]

    if len(articles) != 16:
        failures.append(
            f"[{viewport_label}] Expected 16 <article> nodes in AXTree at scrollY=0, got {len(articles)}"
        )
    if len(empty_articles) != 0:
        failures.append(
            f"[{viewport_label}] Expected 0 empty <article> nodes in AXTree at scrollY=0, got {len(empty_articles)}"
        )
    if len(buttons) != 73:
        failures.append(
            f"[{viewport_label}] Expected 73 button nodes in AXTree at scrollY=0, got {len(buttons)}"
        )
    if len(links) != 19:
        failures.append(
            f"[{viewport_label}] Expected 19 link nodes in AXTree at scrollY=0, got {len(links)}"
        )
    if len(static_texts) != expected_static_text:
        failures.append(
            f"[{viewport_label}] Expected {expected_static_text} StaticText nodes in AXTree at scrollY=0, "
            f"got {len(static_texts)}"
        )


def run_regression_checks(browser, url: str, screenshots_dir: Path | None) -> list[str]:
    failures: list[str] = []
    page_errors: list[str] = []

    # --- 1. Desktop (1280x800) checks ---
    context = browser.new_context(
        viewport={"width": 1280, "height": 800},
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    page.goto(url, wait_until="networkidle")
    page.wait_for_selector("#chunk-15")

    check_ax_tree_at_top(context, page, "desktop 1280x800", 1764, failures)

    desktop_info = page.evaluate(
        """() => {
          const cards = Array.from(document.querySelectorAll('.segment-card'));
          const first = cards[0];
          const tenth = document.getElementById('chunk-10');
          const firstStyle = getComputedStyle(first);
          const tenthStyle = getComputedStyle(tenth);
          const rootFontSize = parseFloat(getComputedStyle(document.documentElement).fontSize);
          return {
            cardCount: cards.length,
            rootFontSize,
            first: {
              contentVisibility: firstStyle.contentVisibility,
              contain: firstStyle.contain,
              paddingTop: parseFloat(firstStyle.paddingTop),
              paddingRight: parseFloat(firstStyle.paddingRight),
              paddingBottom: parseFloat(firstStyle.paddingBottom),
              paddingLeft: parseFloat(firstStyle.paddingLeft),
              borderTopWidth: firstStyle.borderTopWidth,
              borderInlineStartWidth: firstStyle.borderInlineStartWidth,
              isActive: first.classList.contains('is-active'),
            },
            tenth: {
              contentVisibility: tenthStyle.contentVisibility,
              contain: tenthStyle.contain,
              paddingTop: parseFloat(tenthStyle.paddingTop),
              paddingRight: parseFloat(tenthStyle.paddingRight),
            },
          };
        }"""
    )

    if desktop_info["cardCount"] != 16:
        failures.append(f"Expected 16 .segment-card elements, got {desktop_info['cardCount']}")

    for label in ("first", "tenth"):
        card = desktop_info[label]
        if card["contentVisibility"] != "visible":
            failures.append(
                f"Expected {label} .segment-card content-visibility 'visible', got '{card['contentVisibility']}'"
            )
        if card["contain"] != "layout style":
            failures.append(
                f"Expected {label} .segment-card contain 'layout style', got '{card['contain']}'"
            )

    # Verify @container transcript (inline-size > 38rem) padding: 1.25rem 1.45rem
    # Active card compensates by -1px for its 2px border to prevent layout shift.
    rem = desktop_info["rootFontSize"]
    expected_block_wide = 1.25 * rem
    expected_inline_wide = 1.45 * rem
    for label in ("first", "tenth"):
        card = desktop_info[label]
        border_comp = 1.0 if card.get("isActive") else 0.0
        if not math.isclose(card["paddingTop"], expected_block_wide - border_comp, abs_tol=0.5):
            failures.append(
                f"Expected {label} card wide padding-top ~{expected_block_wide - border_comp:.1f}px "
                f"(1.25rem - {border_comp:.0f}px), got {card['paddingTop']:.2f}px"
            )
        if not math.isclose(card["paddingRight"], expected_inline_wide - border_comp, abs_tol=0.5):
            failures.append(
                f"Expected {label} card wide padding-right ~{expected_inline_wide - border_comp:.1f}px "
                f"(1.45rem - {border_comp:.0f}px), got {card['paddingRight']:.2f}px"
            )

    if not desktop_info["first"]["isActive"]:
        failures.append("Expected first .segment-card to have .is-active on initial load")
    if desktop_info["first"]["borderTopWidth"] != "2px" or desktop_info["first"]["borderInlineStartWidth"] != "4px":
        failures.append(
            f"Expected active .segment-card to have 2px border and 4px inline-start accent, got "
            f"borderTopWidth={desktop_info['first']['borderTopWidth']!r}, "
            f"borderInlineStartWidth={desktop_info['first']['borderInlineStartWidth']!r}"
        )

    if screenshots_dir:
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshots_dir / "containment-01-desktop-initial.png"))

    # --- 2. Scroll to offscreen #chunk-10 via scrollIntoView ---
    scroll_info = page.evaluate(
        """() => new Promise((resolve) => {
          const el = document.getElementById('chunk-10');
          el.scrollIntoView({ behavior: 'instant', block: 'center' });
          requestAnimationFrame(() => requestAnimationFrame(() => {
            const rect = el.getBoundingClientRect();
            const vh = window.innerHeight;
            const visibleTop = Math.max(rect.top, 0);
            const visibleBottom = Math.min(rect.bottom, vh);
            const visibleHeight = Math.max(0, visibleBottom - visibleTop);
            const words = el.querySelectorAll('.word').length;
            resolve({
              top: rect.top,
              bottom: rect.bottom,
              height: rect.height,
              width: rect.width,
              viewportHeight: vh,
              visibleHeight,
              scrollY: window.scrollY,
              words,
            });
          }));
        })"""
    )

    if scroll_info["height"] <= 0 or scroll_info["width"] <= 0:
        failures.append(f"Expected #chunk-10 to have positive dimensions after scrollIntoView, got {scroll_info}")
    if scroll_info["visibleHeight"] <= 0:
        failures.append(f"Expected #chunk-10 to land inside viewport after scrollIntoView, got {scroll_info}")
    if scroll_info["top"] < -scroll_info["height"] or scroll_info["top"] >= scroll_info["viewportHeight"]:
        failures.append(f"Expected #chunk-10 top within viewport range, got {scroll_info}")
    if scroll_info["words"] <= 0:
        failures.append(f"Expected #chunk-10 to contain rendered .word elements, got {scroll_info['words']}")

    if screenshots_dir:
        page.screenshot(path=str(screenshots_dir / "containment-02-chunk-10-scrolled.png"))

    # --- 3. Toggle notes and verify #chunk-10 expands cleanly without errors ---
    page.click("#toggle-notes")
    page.wait_for_function("() => document.body.classList.contains('show-notes')", timeout=5000)
    notes_info = page.evaluate(
        """() => new Promise((resolve) => {
          requestAnimationFrame(() => requestAnimationFrame(() => {
            const el = document.getElementById('chunk-10');
            const rect = el.getBoundingClientRect();
            resolve({
              noteCount: document.querySelectorAll('.visual-note').length,
              chunk10Height: rect.height,
            });
          }));
        })"""
    )
    if notes_info["noteCount"] != 82:
        failures.append(f"Expected 82 .visual-note spans after enabling notes, got {notes_info['noteCount']}")
    if notes_info["chunk10Height"] <= 0:
        failures.append(f"Expected positive #chunk-10 height after enabling notes, got {notes_info}")

    context.close()

    # --- 4. Narrow viewport (390x844) @container fallback check ---
    narrow_context = browser.new_context(
        viewport={"width": 390, "height": 844},
        reduced_motion="reduce",
    )
    narrow_page = narrow_context.new_page()
    narrow_page.on("pageerror", lambda err: page_errors.append(str(err)))
    narrow_page.goto(url, wait_until="networkidle")
    narrow_page.wait_for_selector("#chunk-15")

    check_ax_tree_at_top(narrow_context, narrow_page, "mobile 390x844", 1762, failures)

    narrow_info = narrow_page.evaluate(
        """() => {
          const first = document.querySelector('.segment-card');
          const style = getComputedStyle(first);
          const rootFontSize = parseFloat(getComputedStyle(document.documentElement).fontSize);
          return {
            rootFontSize,
            isActive: first.classList.contains('is-active'),
            paddingTop: parseFloat(style.paddingTop),
            paddingRight: parseFloat(style.paddingRight),
            contentVisibility: style.contentVisibility,
            contain: style.contain,
          };
        }"""
    )
    narrow_rem = narrow_info["rootFontSize"]
    narrow_comp = 1.0 if narrow_info["isActive"] else 0.0
    expected_block_narrow = 1.0 * narrow_rem - narrow_comp
    expected_inline_narrow = 1.05 * narrow_rem - narrow_comp
    if not math.isclose(narrow_info["paddingTop"], expected_block_narrow, abs_tol=0.5):
        failures.append(
            f"Expected narrow card padding-top ~{expected_block_narrow:.1f}px (1rem - {narrow_comp:.0f}px), "
            f"got {narrow_info['paddingTop']:.2f}px"
        )
    if not math.isclose(narrow_info["paddingRight"], expected_inline_narrow, abs_tol=0.5):
        failures.append(
            f"Expected narrow card padding-right ~{expected_inline_narrow:.1f}px (1.05rem - {narrow_comp:.0f}px), "
            f"got {narrow_info['paddingRight']:.2f}px"
        )
    if narrow_info["contentVisibility"] != "visible":
        failures.append(
            f"Expected narrow card content-visibility 'visible', got '{narrow_info['contentVisibility']}'"
        )
    if narrow_info["contain"] != "layout style":
        failures.append(
            f"Expected narrow card contain 'layout style', got '{narrow_info['contain']}'"
        )

    if screenshots_dir:
        narrow_page.screenshot(path=str(screenshots_dir / "containment-03-mobile-initial.png"))

    narrow_context.close()

    # --- 5. Theme-switch transition suppression under reduced_motion="no-preference" ---
    theme_context = browser.new_context(
        viewport={"width": 1280, "height": 800},
        reduced_motion="no-preference",
    )
    theme_page = theme_context.new_page()
    theme_page.on("pageerror", lambda err: page_errors.append(str(err)))
    theme_page.goto(url, wait_until="networkidle")
    theme_page.wait_for_selector("#chunk-15")

    initial_theme_state = theme_page.evaluate(
        """() => ({
          hasSwitchingClass: document.documentElement.classList.contains('theme-switching'),
          wordTransition: getComputedStyle(document.querySelector('.word')).transitionDuration,
          chipTransition: getComputedStyle(document.querySelector('.chip')).transitionDuration,
        })"""
    )
    if initial_theme_state["hasSwitchingClass"]:
        failures.append("Expected :root not to have .theme-switching on initial load")
    if initial_theme_state["wordTransition"] != "0.08s, 0.08s":
        failures.append(
            f"Expected initial .word transitionDuration '0.08s, 0.08s', got {initial_theme_state['wordTransition']!r}"
        )
    if initial_theme_state["chipTransition"] != "0.14s, 0.14s, 0.14s":
        failures.append(
            f"Expected initial .chip transitionDuration '0.14s, 0.14s, 0.14s', got {initial_theme_state['chipTransition']!r}"
        )

    # Auto -> Light
    theme_page.click("#toggle-theme")
    theme_page.wait_for_function(
        "() => document.documentElement.getAttribute('data-theme') === 'light' && !document.documentElement.classList.contains('theme-switching')",
        timeout=5000,
    )

    for switch_label, expected_attr in (("Light -> Dark", "dark"), ("Dark -> Auto", None)):
        switch_info = theme_page.evaluate(
            """() => new Promise((resolve) => {
              const btn = document.getElementById('toggle-theme');
              btn.click();
              const hasClassSync = document.documentElement.classList.contains('theme-switching');
              const themeAttrSync = document.documentElement.getAttribute('data-theme');
              requestAnimationFrame(() => {
                const animsDuringRaf1 = document.getAnimations().length;
                requestAnimationFrame(() => {
                  requestAnimationFrame(() => {
                    resolve({
                      hasClassSync,
                      themeAttrSync,
                      animsDuringRaf1,
                      animsAfter: document.getAnimations().length,
                      hasClassAfter: document.documentElement.classList.contains('theme-switching'),
                      wordTransitionAfter: getComputedStyle(document.querySelector('.word')).transitionDuration,
                      chipTransitionAfter: getComputedStyle(document.querySelector('.chip')).transitionDuration,
                    });
                  });
                });
              });
            })"""
        )
        if not switch_info["hasClassSync"]:
            failures.append(f"[{switch_label}] Expected .theme-switching on :root synchronously on click")
        if switch_info["themeAttrSync"] != expected_attr:
            failures.append(
                f"[{switch_label}] Expected data-theme={expected_attr!r}, got {switch_info['themeAttrSync']!r}"
            )
        if switch_info["animsDuringRaf1"] != 0:
            failures.append(
                f"[{switch_label}] Expected 0 active animations during theme switch, got {switch_info['animsDuringRaf1']}"
            )
        if switch_info["animsAfter"] != 0:
            failures.append(
                f"[{switch_label}] Expected 0 active animations after theme switch, got {switch_info['animsAfter']}"
            )
        if switch_info["hasClassAfter"]:
            failures.append(f"[{switch_label}] Expected .theme-switching to be removed after switch")
        if switch_info["wordTransitionAfter"] != "0.08s, 0.08s":
            failures.append(
                f"[{switch_label}] Expected .word transitionDuration restored to '0.08s, 0.08s', "
                f"got {switch_info['wordTransitionAfter']!r}"
            )
        if switch_info["chipTransitionAfter"] != "0.14s, 0.14s, 0.14s":
            failures.append(
                f"[{switch_label}] Expected .chip transitionDuration restored to '0.14s, 0.14s, 0.14s', "
                f"got {switch_info['chipTransitionAfter']!r}"
            )
        if screenshots_dir and expected_attr == "dark":
            theme_page.screenshot(path=str(screenshots_dir / "containment-04-desktop-dark.png"))

    # Rapid double-click within one frame (Auto -> Light -> Dark)
    rapid_info = theme_page.evaluate(
        """() => new Promise((resolve) => {
          const btn = document.getElementById('toggle-theme');
          btn.click();
          btn.click();
          const hasClassSync = document.documentElement.classList.contains('theme-switching');
          const themeAttrSync = document.documentElement.getAttribute('data-theme');
          requestAnimationFrame(() => {
            const animsDuringRaf1 = document.getAnimations().length;
            requestAnimationFrame(() => {
              requestAnimationFrame(() => {
                resolve({
                  hasClassSync,
                  themeAttrSync,
                  animsDuringRaf1,
                  hasClassAfter: document.documentElement.classList.contains('theme-switching'),
                  wordTransitionAfter: getComputedStyle(document.querySelector('.word')).transitionDuration,
                  chipTransitionAfter: getComputedStyle(document.querySelector('.chip')).transitionDuration,
                });
              });
            });
          });
        })"""
    )
    if not rapid_info["hasClassSync"] or rapid_info["themeAttrSync"] != "dark":
        failures.append(f"[Rapid double-click] Unexpected sync state: {rapid_info}")
    if rapid_info["animsDuringRaf1"] != 0:
        failures.append(
            f"[Rapid double-click] Expected 0 active animations during rapid theme switch, got {rapid_info['animsDuringRaf1']}"
        )
    if rapid_info["hasClassAfter"]:
        failures.append("[Rapid double-click] Expected .theme-switching to be removed after rapid switch")
    if rapid_info["wordTransitionAfter"] != "0.08s, 0.08s":
        failures.append(
            f"[Rapid double-click] Expected .word transitionDuration restored, got {rapid_info['wordTransitionAfter']!r}"
        )
    if rapid_info["chipTransitionAfter"] != "0.14s, 0.14s, 0.14s":
        failures.append(
            f"[Rapid double-click] Expected .chip transitionDuration restored, got {rapid_info['chipTransitionAfter']!r}"
        )

    theme_context.close()

    for err in page_errors:
        failures.append(f"Uncaught pageerror: {err}")

    return failures


def run_benchmark(browser, url: str, runs: int = 5) -> dict:
    metrics: dict[str, list[float]] = {
        "initial_paint_ms": [],
        "toggle_theme_light_to_dark_ms": [],
        "toggle_theme_dark_to_auto_ms": [],
        "toggle_vowels_ms": [],
        "toggle_notes_ms": [],
        "toggle_loop_ms": [],
    }

    for _ in range(runs):
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            reduced_motion="no-preference",
        )
        page = context.new_page()
        cdp = context.new_cdp_session(page)
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})

        # Measure initial load + render paint
        page.goto(url, wait_until="load")
        page.wait_for_selector(".segment-card")
        initial_ms = page.evaluate(
            """() => new Promise((resolve) => {
              requestAnimationFrame(() => requestAnimationFrame(() => {
                resolve(performance.now());
              }));
            })"""
        )
        metrics["initial_paint_ms"].append(initial_ms)

        # Advance Auto -> Light and settle before measuring real color-scheme switches
        page.click("#toggle-theme")
        page.wait_for_function(
            "() => document.documentElement.getAttribute('data-theme') === 'light' && !document.documentElement.classList.contains('theme-switching')",
            timeout=10000,
        )

        # Measure theme toggle (Light -> Dark) under normal motion
        light_to_dark_ms = page.evaluate(
            """() => new Promise((resolve) => {
              const btn = document.getElementById('toggle-theme');
              const t0 = performance.now();
              btn.click();
              requestAnimationFrame(() => requestAnimationFrame(() => {
                resolve(performance.now() - t0);
              }));
            })"""
        )
        metrics["toggle_theme_light_to_dark_ms"].append(light_to_dark_ms)

        page.wait_for_function(
            "() => !document.documentElement.classList.contains('theme-switching')",
            timeout=10000,
        )

        # Measure theme toggle (Dark -> Auto) under normal motion
        dark_to_auto_ms = page.evaluate(
            """() => new Promise((resolve) => {
              const btn = document.getElementById('toggle-theme');
              const t0 = performance.now();
              btn.click();
              requestAnimationFrame(() => requestAnimationFrame(() => {
                resolve(performance.now() - t0);
              }));
            })"""
        )
        metrics["toggle_theme_dark_to_auto_ms"].append(dark_to_auto_ms)

        # Measure vowels toggle (wait for fetch on first click, then measure toggle off->on)
        page.click("#toggle-vowels")
        page.wait_for_function(
            "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
            timeout=10000,
        )
        vowels_ms = page.evaluate(
            """() => new Promise((resolve) => {
              const btn = document.getElementById('toggle-vowels');
              const t0 = performance.now();
              btn.click();
              requestAnimationFrame(() => requestAnimationFrame(() => {
                resolve(performance.now() - t0);
              }));
            })"""
        )
        metrics["toggle_vowels_ms"].append(vowels_ms)

        # Measure notes toggle (hydrate first, then toggle off and measure toggle on)
        page.click("#toggle-notes")
        page.wait_for_function("() => document.body.classList.contains('show-notes')", timeout=10000)
        page.click("#toggle-notes")
        page.wait_for_function("() => !document.body.classList.contains('show-notes')", timeout=5000)
        notes_ms = page.evaluate(
            """() => new Promise((resolve) => {
              const btn = document.getElementById('toggle-notes');
              const t0 = performance.now();
              btn.click();
              requestAnimationFrame(() => requestAnimationFrame(() => {
                resolve(performance.now() - t0);
              }));
            })"""
        )
        metrics["toggle_notes_ms"].append(notes_ms)

        # Measure loop toggle
        loop_ms = page.evaluate(
            """() => new Promise((resolve) => {
              const btn = document.getElementById('toggle-loop');
              const t0 = performance.now();
              btn.click();
              requestAnimationFrame(() => requestAnimationFrame(() => {
                resolve(performance.now() - t0);
              }));
            })"""
        )
        metrics["toggle_loop_ms"].append(loop_ms)

        context.close()

    return {
        k: {
            "median_ms": round(statistics.median(v), 1),
            "runs_ms": [round(x, 1) for x in v],
        }
        for k, v in metrics.items()
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify .segment-card CSS containment, AXTree exposure, and benchmark.")
    parser.add_argument("--benchmark", action="store_true", help="Also run 4x CPU CDP benchmark (5 runs).")
    parser.add_argument("--benchmark-only", action="store_true", help="Run only the 4x CPU CDP benchmark.")
    parser.add_argument("--runs", type=int, default=5, help="Number of benchmark runs (default: 5).")
    parser.add_argument("--screenshots-dir", type=Path, default=None, help="Directory to save screenshots.")
    args = parser.parse_args()

    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    failures: list[str] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            if not args.benchmark_only:
                failures = run_regression_checks(browser, url, args.screenshots_dir)
            if args.benchmark or args.benchmark_only:
                bench = run_benchmark(browser, url, runs=args.runs)
                print("BENCHMARK_4X_CPU:", json.dumps(bench, indent=2))
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    if failures:
        print("FAILURES:")
        for f in failures:
            print(f"  - {f}")
        return 1

    if not args.benchmark_only:
        print(
            "PASS: .segment-card contain: layout style, AXTree exposure, @container padding, "
            "and #chunk-10 scrollIntoView verified."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
