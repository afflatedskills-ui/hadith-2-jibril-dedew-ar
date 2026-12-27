#!/usr/bin/env python3
"""End-to-end Playwright verification for lazy-loaded transcript vowels and visual notes.

Verifies:
1. Initial load fetches only data/transcript.json (never vowels or notes) and creates
   0 .visual-note DOM nodes (3,134 nodes in #segments-container instead of 3,914).
2. #toggle-vowels and the 'V' keyboard shortcut lazily fetch data/transcript-vowels.json
   once, cache it, and update .word spans and #active-word-preview.
3. #toggle-notes lazily fetches data/transcript-notes.json once, hydrates all 260
   .visual-note spans in their exact inline positions, and toggles visibility via CSS
   without refetching or duplicating nodes.
4. Edge cases: rapid double-click deduplication, toggling off before a delayed fetch
   resolves, and fetch-failure recovery with retry + aria-live announcement.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

from verify_playback_sync import start_static_server

REPO_ROOT = Path(__file__).resolve().parent.parent


def count_nodes_in_segments(page) -> int:
    return page.evaluate(
        """() => {
          const root = document.getElementById('segments-container');
          const walker = document.createTreeWalker(root, NodeFilter.SHOW_ALL);
          let count = 0;
          while (walker.nextNode()) count++;
          return count;
        }"""
    )


def run_suite(screenshot_dir: str | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    vowels_data = json.loads((REPO_ROOT / "data" / "transcript-vowels.json").read_text("utf-8"))
    notes_data = json.loads((REPO_ROOT / "data" / "transcript-notes.json").read_text("utf-8"))
    failures = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()

            requested_urls = []
            page.on("request", lambda req: requested_urls.append(req.url))

            page.goto(url, wait_until="networkidle")
            page.wait_for_selector(".word")

            # --- 1. Initial load checks ---
            transcript_reqs = [u for u in requested_urls if u.endswith("data/transcript.json")]
            vowels_reqs = [u for u in requested_urls if u.endswith("data/transcript-vowels.json")]
            notes_reqs = [u for u in requested_urls if u.endswith("data/transcript-notes.json")]

            if len(transcript_reqs) < 1:
                failures.append("Expected data/transcript.json to be fetched on initial load")
            if len(vowels_reqs) != 0:
                failures.append(f"Expected 0 vowels fetches on initial load, got {len(vowels_reqs)}")
            if len(notes_reqs) != 0:
                failures.append(f"Expected 0 notes fetches on initial load, got {len(notes_reqs)}")

            initial_word_count = page.locator(".word").count()
            initial_note_count = page.locator(".visual-note").count()
            initial_dom_nodes = count_nodes_in_segments(page)

            if initial_word_count != 795:
                failures.append(f"Expected 795 .word spans, got {initial_word_count}")
            if initial_note_count != 0:
                failures.append(f"Expected 0 .visual-note spans on initial load, got {initial_note_count}")
            if initial_dom_nodes != 3134:
                failures.append(f"Expected 3134 DOM nodes in #segments-container initially, got {initial_dom_nodes}")

            if screenshot_dir:
                os.makedirs(screenshot_dir, exist_ok=True)
                page.screenshot(path=os.path.join(screenshot_dir, "01-default-load.png"))

            # --- 2. Full vowels lazy-load via #toggle-vowels and 'V' shortcut ---
            # Click first word so #active-word-preview is populated and pause at word 0
            first_word_std = page.locator(".word").first.text_content()
            page.evaluate("() => { document.getElementById('audio-el').muted = true; }")
            page.locator(".word").first.click()
            page.wait_for_function(
                "() => { const a = document.getElementById('audio-el'); return a.readyState >= 1 && a.currentTime >= 0.85; }",
                timeout=10000,
            )
            page.evaluate("() => { const a = document.getElementById('audio-el'); a.pause(); a.currentTime = 0.95; }")
            page.wait_for_function(
                "() => document.querySelector('.word').classList.contains('is-active')",
                timeout=5000,
            )
            preview_std = page.locator("#active-word-preview").text_content()
            if preview_std != first_word_std:
                failures.append(f"Expected preview '{first_word_std}', got '{preview_std}'")

            page.click("#toggle-vowels")
            page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
                timeout=5000,
            )

            vowels_reqs = [u for u in requested_urls if u.endswith("data/transcript-vowels.json")]
            if len(vowels_reqs) != 1:
                failures.append(f"Expected 1 vowels fetch after first enable, got {len(vowels_reqs)}")

            first_word_full = page.locator(".word").first.text_content()
            preview_full = page.locator("#active-word-preview").text_content()
            if first_word_full != vowels_data[0]:
                failures.append(f"Expected first word full vowels '{vowels_data[0]}', got '{first_word_full}'")
            if preview_full != vowels_data[0]:
                failures.append(f"Expected active-word-preview '{vowels_data[0]}', got '{preview_full}'")

            if screenshot_dir:
                page.screenshot(path=os.path.join(screenshot_dir, "02-full-vowels.png"))

            # Toggle off and back on via keyboard shortcut 'V' — must not refetch
            page.keyboard.press("v")
            page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Standard'",
                timeout=5000,
            )
            if page.locator(".word").first.text_content() != first_word_std:
                failures.append("Pressing V did not restore standard vowels")

            page.keyboard.press("v")
            page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
                timeout=5000,
            )
            vowels_reqs = [u for u in requested_urls if u.endswith("data/transcript-vowels.json")]
            if len(vowels_reqs) != 1:
                failures.append(f"Expected cached vowels (still 1 fetch), got {len(vowels_reqs)}")

            # --- 3. Visual notes lazy-load, inline ordering, and CSS toggle caching ---
            page.click("#toggle-notes")
            page.wait_for_function(
                "() => document.body.classList.contains('show-notes') && document.querySelectorAll('.visual-note').length === 260",
                timeout=5000,
            )

            notes_reqs = [u for u in requested_urls if u.endswith("data/transcript-notes.json")]
            if len(notes_reqs) != 1:
                failures.append(f"Expected 1 notes fetch after first enable, got {len(notes_reqs)}")

            hydrated_dom_nodes = count_nodes_in_segments(page)
            if hydrated_dom_nodes != 3914:
                failures.append(f"Expected 3914 DOM nodes after hydrating 260 notes, got {hydrated_dom_nodes}")

            # Verify inline ordering in segment 0 ar, ms, en
            seg0_order = page.evaluate(
                """() => {
                  const card = document.getElementById('chunk-0');
                  const arChildren = Array.from(card.querySelector('.arabic-block').children)
                    .slice(0, 4)
                    .map(el => ({
                      cls: el.classList.contains('visual-note') ? 'visual-note' : (el.classList.contains('word') ? 'word' : el.className),
                      text: el.textContent.slice(0, 12),
                    }));
                  const enNodes = Array.from(card.querySelector('.translation-en').childNodes)
                    .map(n => n.nodeType === 1 ? n.className : (n.textContent.trim() ? 'TEXT' : 'SPACE'))
                    .filter(x => x !== 'SPACE')
                    .slice(0, 6);
                  return { arChildren, enNodes };
                }"""
            )
            if [c["cls"] for c in seg0_order["arChildren"][:3]] != ["visual-note", "visual-note", "word"]:
                failures.append(f"Unexpected seg0 ar inline order: {seg0_order['arChildren']}")
            if seg0_order["enNodes"][:5] != ["lang-tag", "visual-note", "visual-note", "TEXT", "visual-note"]:
                failures.append(f"Unexpected seg0 en inline order: {seg0_order['enNodes']}")

            if screenshot_dir:
                page.screenshot(path=os.path.join(screenshot_dir, "03-visual-notes.png"))

            # Toggle notes off and back on — CSS hides/shows without refetch or duplicate DOM nodes
            page.click("#toggle-notes")
            page.wait_for_function("() => !document.body.classList.contains('show-notes')", timeout=5000)
            note_display_off = page.evaluate(
                "() => getComputedStyle(document.querySelector('.visual-note')).display"
            )
            if note_display_off != "none":
                failures.append(f"Expected .visual-note display:none when off, got {note_display_off}")

            page.click("#toggle-notes")
            page.wait_for_function("() => document.body.classList.contains('show-notes')", timeout=5000)
            note_display_on = page.evaluate(
                "() => getComputedStyle(document.querySelector('.visual-note')).display"
            )
            if note_display_on == "none":
                failures.append("Expected .visual-note visible when toggled back on")
            if page.locator(".visual-note").count() != 260:
                failures.append(f"Expected 260 .visual-note spans after re-toggle, got {page.locator('.visual-note').count()}")
            notes_reqs = [u for u in requested_urls if u.endswith("data/transcript-notes.json")]
            if len(notes_reqs) != 1:
                failures.append(f"Expected cached notes (still 1 fetch), got {len(notes_reqs)}")

            page.close()

            # --- 4. Edge cases: deduplication, toggle-off mid-flight, and error retry ---
            edge_page = context.new_page()
            vowels_hits = {"count": 0}
            notes_hits = {"count": 0}

            def handle_vowels(route):
                vowels_hits["count"] += 1
                if vowels_hits["count"] == 1:
                    route.fulfill(status=500, body="Server error")
                else:
                    time.sleep(0.25)
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps(vowels_data),
                    )

            def handle_notes(route):
                notes_hits["count"] += 1
                if notes_hits["count"] == 1:
                    route.fulfill(status=500, body="Server error")
                else:
                    time.sleep(0.25)
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps(notes_data),
                    )

            edge_page.route("**/data/transcript-vowels.json", handle_vowels)
            edge_page.route("**/data/transcript-notes.json", handle_notes)
            edge_page.goto(url, wait_until="networkidle")
            edge_page.wait_for_selector(".word")

            # 4a. Vowels failure -> reverts aria-pressed, announces error, allows retry
            edge_page.click("#toggle-vowels")
            edge_page.wait_for_function(
                "() => document.getElementById('live-status').textContent.includes('Failed')",
                timeout=5000,
            )
            if edge_page.get_attribute("#toggle-vowels", "aria-pressed") != "false":
                failures.append("Expected #toggle-vowels aria-pressed='false' after fetch failure")

            # 4b. Rapid double-click (on then off before delayed response resolves)
            edge_page.click("#toggle-vowels")
            edge_page.wait_for_timeout(40)
            edge_page.click("#toggle-vowels")
            edge_page.wait_for_timeout(400)  # allow delayed fetch to resolve

            if vowels_hits["count"] != 2:
                failures.append(f"Expected 2 total vowels requests (1 fail + 1 deduped retry), got {vowels_hits['count']}")
            if edge_page.get_attribute("#toggle-vowels", "aria-pressed") != "false":
                failures.append("Toggling vowels off mid-flight was forced back on after fetch resolved")

            # Enabling again should use the now-cached data with 0 extra fetches
            edge_page.click("#toggle-vowels")
            edge_page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
                timeout=5000,
            )
            if vowels_hits["count"] != 2:
                failures.append(f"Expected cached vowels after mid-flight cancel, got {vowels_hits['count']} fetches")

            # 4c. Notes failure -> reverts aria-pressed, announces error, allows retry
            edge_page.click("#toggle-notes")
            edge_page.wait_for_function(
                "() => document.getElementById('live-status').textContent.includes('Failed to load visual notes')",
                timeout=5000,
            )
            if edge_page.get_attribute("#toggle-notes", "aria-pressed") != "false":
                failures.append("Expected #toggle-notes aria-pressed='false' after fetch failure")

            # 4d. Rapid double-click on notes (on then off mid-flight)
            edge_page.click("#toggle-notes")
            edge_page.wait_for_timeout(40)
            edge_page.click("#toggle-notes")
            edge_page.wait_for_timeout(400)

            if notes_hits["count"] != 2:
                failures.append(f"Expected 2 total notes requests (1 fail + 1 deduped retry), got {notes_hits['count']}")
            if edge_page.evaluate("() => document.body.classList.contains('show-notes')"):
                failures.append("Toggling notes off mid-flight was forced back on after fetch resolved")

            # Enabling again should synchronously show the hydrated notes with 0 extra fetches
            edge_page.click("#toggle-notes")
            edge_page.wait_for_function("() => document.body.classList.contains('show-notes')", timeout=5000)
            if notes_hits["count"] != 2:
                failures.append(f"Expected cached notes after mid-flight cancel, got {notes_hits['count']} fetches")
            if edge_page.locator(".visual-note").count() != 260:
                failures.append(f"Expected 260 hydrated notes after retry, got {edge_page.locator('.visual-note').count()}")

            edge_page.close()
            browser.close()
    finally:
        httpd.shutdown()

    if failures:
        print("FAILED:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("PASSED: Lazy-loaded transcript vowels and visual notes verified (all checks + edge cases).")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshot-dir", default=None, help="Optional directory to save verification screenshots")
    args = parser.parse_args()
    sys.exit(run_suite(screenshot_dir=args.screenshot_dir))


if __name__ == "__main__":
    main()
