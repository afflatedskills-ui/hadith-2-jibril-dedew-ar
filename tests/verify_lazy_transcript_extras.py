#!/usr/bin/env python3
"""End-to-end Playwright verification for lazy-loaded transcript vowels and visual notes.

Verifies:
1. Initial load fetches only data/transcript.json (never vowels or notes) and creates
   0 .visual-note DOM nodes.
2. #toggle-vowels and the 'V' keyboard shortcut lazily fetch data/transcript-vowels.json
   once, cache it, update .word spans and #active-word-preview, and announce mode
   changes in #live-status (role="status") without uncaught page errors.
3. #toggle-notes lazily fetches data/transcript-notes.json once, hydrates all 82 Arabic
   .visual-note spans in their exact inline positions, and toggles visibility via CSS
   without refetching or duplicating nodes.
4. Edge cases: HTTP 500 fetch failures expose errors in #player-alert (role="alert")
   and recover via #btn-alert-retry for both toggles; rapid double-click deduplication
   and toggling off before a delayed fetch resolves keep the toggle off and cache data.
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
EXPECTED_ARABIC_NOTES = 82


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
    page_errors = []

    def attach_error_listener(p_obj, label: str):
        p_obj.on("pageerror", lambda err: page_errors.append(f"[{label}] {err}"))

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            page = context.new_page()
            attach_error_listener(page, "main")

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
            if initial_dom_nodes <= 0:
                failures.append(f"Expected positive DOM node count in #segments-container, got {initial_dom_nodes}")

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
            page.wait_for_function(
                "() => document.getElementById('live-status').textContent === 'Full Arabic vowels enabled'",
                timeout=5000,
            )
            if page.get_attribute("#toggle-vowels", "aria-pressed") != "true":
                failures.append("Expected #toggle-vowels aria-pressed='true' after first activation")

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

            # Toggle off and back on via keyboard shortcut 'V' — must announce status and not refetch
            page.keyboard.press("v")
            page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Standard'",
                timeout=5000,
            )
            page.wait_for_function(
                "() => document.getElementById('live-status').textContent === 'Standard Arabic reader enabled'",
                timeout=5000,
            )
            if page.get_attribute("#toggle-vowels", "aria-pressed") != "false":
                failures.append("Expected #toggle-vowels aria-pressed='false' after pressing V to disable")
            if page.locator(".word").first.text_content() != first_word_std:
                failures.append("Pressing V did not restore standard vowels")

            page.keyboard.press("v")
            page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
                timeout=5000,
            )
            page.wait_for_function(
                "() => document.getElementById('live-status').textContent === 'Full Arabic vowels enabled'",
                timeout=5000,
            )
            vowels_reqs = [u for u in requested_urls if u.endswith("data/transcript-vowels.json")]
            if len(vowels_reqs) != 1:
                failures.append(f"Expected cached vowels (still 1 fetch), got {len(vowels_reqs)}")

            # --- 3. Visual notes lazy-load, inline ordering, and CSS toggle caching ---
            page.click("#toggle-notes")
            page.wait_for_function(
                f"() => document.body.classList.contains('show-notes') && document.querySelectorAll('.visual-note').length === {EXPECTED_ARABIC_NOTES}",
                timeout=5000,
            )

            notes_reqs = [u for u in requested_urls if u.endswith("data/transcript-notes.json")]
            if len(notes_reqs) != 1:
                failures.append(f"Expected 1 notes fetch after first enable, got {len(notes_reqs)}")

            hydrated_dom_nodes = count_nodes_in_segments(page)
            expected_hydrated_nodes = initial_dom_nodes + EXPECTED_ARABIC_NOTES * 3
            if hydrated_dom_nodes != expected_hydrated_nodes:
                failures.append(
                    f"Expected {expected_hydrated_nodes} DOM nodes after hydrating {EXPECTED_ARABIC_NOTES} notes, got {hydrated_dom_nodes}"
                )

            # Verify inline ordering in segment 0 Arabic block
            seg0_order = page.evaluate(
                """() => {
                  const card = document.getElementById('chunk-0');
                  return Array.from(card.querySelector('.arabic-block').children)
                    .slice(0, 4)
                    .map(el => ({
                      cls: el.classList.contains('visual-note') ? 'visual-note' : (el.classList.contains('word') ? 'word' : el.className),
                      text: el.textContent.slice(0, 12),
                    }));
                }"""
            )
            if [c["cls"] for c in seg0_order[:3]] != ["visual-note", "visual-note", "word"]:
                failures.append(f"Unexpected seg0 ar inline order: {seg0_order}")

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
            if page.locator(".visual-note").count() != EXPECTED_ARABIC_NOTES:
                failures.append(
                    f"Expected {EXPECTED_ARABIC_NOTES} .visual-note spans after re-toggle, got {page.locator('.visual-note').count()}"
                )
            notes_reqs = [u for u in requested_urls if u.endswith("data/transcript-notes.json")]
            if len(notes_reqs) != 1:
                failures.append(f"Expected cached notes (still 1 fetch), got {len(notes_reqs)}")

            page.close()

            # --- 3b. First-time activation via keyboard 'V' on a fresh page ---
            kbd_page = context.new_page()
            attach_error_listener(kbd_page, "keyboard-first-v")
            kbd_page.goto(url, wait_until="networkidle")
            kbd_page.wait_for_selector(".word")
            kbd_page.keyboard.press("v")
            kbd_page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
                timeout=5000,
            )
            kbd_page.wait_for_function(
                "() => document.getElementById('live-status').textContent === 'Full Arabic vowels enabled'",
                timeout=5000,
            )
            if kbd_page.get_attribute("#toggle-vowels", "aria-pressed") != "true":
                failures.append("Expected #toggle-vowels aria-pressed='true' after first-time keyboard V activation")
            if kbd_page.locator(".word").first.text_content() != vowels_data[0]:
                failures.append("First-time keyboard V activation did not apply full vowels")
            kbd_page.close()

            # --- 4. Edge cases: HTTP 500 error alerts in #player-alert + Retry recovery ---
            edge_page = context.new_page()
            attach_error_listener(edge_page, "error-retry")
            vowels_hits = {"count": 0}
            notes_hits = {"count": 0}

            def handle_vowels_retry(route):
                vowels_hits["count"] += 1
                if vowels_hits["count"] == 1:
                    route.fulfill(status=500, body="Server error")
                else:
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps(vowels_data),
                    )

            def handle_notes_retry(route):
                notes_hits["count"] += 1
                if notes_hits["count"] == 1:
                    route.fulfill(status=500, body="Server error")
                else:
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps(notes_data),
                    )

            edge_page.route("**/data/transcript-vowels.json", handle_vowels_retry)
            edge_page.route("**/data/transcript-notes.json", handle_notes_retry)
            edge_page.goto(url, wait_until="networkidle")
            edge_page.wait_for_selector(".word")

            # 4a. Vowels HTTP 500 -> reverts aria-pressed, announces in #player-alert (role="alert"), recovers on Retry
            edge_page.click("#toggle-vowels")
            edge_page.wait_for_function(
                "() => { const a = document.getElementById('player-alert'); return !a.hidden && document.getElementById('player-alert-text').textContent.includes('Failed to load full Arabic vowels.'); }",
                timeout=5000,
            )
            if edge_page.get_attribute("#player-alert", "role") != "alert":
                failures.append("Expected #player-alert role='alert'")
            if edge_page.get_attribute("#toggle-vowels", "aria-pressed") != "false":
                failures.append("Expected #toggle-vowels aria-pressed='false' after fetch failure")
            if edge_page.evaluate("() => document.getElementById('btn-alert-retry').hidden"):
                failures.append("Expected #btn-alert-retry visible for vowels failure alert")

            if screenshot_dir:
                edge_page.screenshot(path=os.path.join(screenshot_dir, "04-vowels-error-alert.png"))

            edge_page.click("#btn-alert-retry")
            edge_page.wait_for_function(
                "() => document.getElementById('player-alert').hidden && document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
                timeout=5000,
            )
            edge_page.wait_for_function(
                "() => document.getElementById('live-status').textContent === 'Full Arabic vowels enabled'",
                timeout=5000,
            )
            if edge_page.get_attribute("#toggle-vowels", "aria-pressed") != "true":
                failures.append("Expected #toggle-vowels aria-pressed='true' after Retry recovery")
            if vowels_hits["count"] != 2:
                failures.append(f"Expected 2 vowels requests (1 fail + 1 Retry), got {vowels_hits['count']}")

            # 4b. Notes HTTP 500 -> reverts aria-pressed, announces in #player-alert (role="alert"), recovers on Retry
            edge_page.click("#toggle-notes")
            edge_page.wait_for_function(
                "() => { const a = document.getElementById('player-alert'); return !a.hidden && document.getElementById('player-alert-text').textContent.includes('Failed to load visual notes.'); }",
                timeout=5000,
            )
            if edge_page.get_attribute("#toggle-notes", "aria-pressed") != "false":
                failures.append("Expected #toggle-notes aria-pressed='false' after fetch failure")
            if edge_page.evaluate("() => document.getElementById('btn-alert-retry').hidden"):
                failures.append("Expected #btn-alert-retry visible for notes failure alert")

            if screenshot_dir:
                edge_page.screenshot(path=os.path.join(screenshot_dir, "05-notes-error-alert.png"))

            edge_page.click("#btn-alert-retry")
            edge_page.wait_for_function(
                f"() => document.getElementById('player-alert').hidden && document.body.classList.contains('show-notes') && document.querySelectorAll('.visual-note').length === {EXPECTED_ARABIC_NOTES}",
                timeout=5000,
            )
            if edge_page.get_attribute("#toggle-notes", "aria-pressed") != "true":
                failures.append("Expected #toggle-notes aria-pressed='true' after Retry recovery")
            if notes_hits["count"] != 2:
                failures.append(f"Expected 2 notes requests (1 fail + 1 Retry), got {notes_hits['count']}")

            edge_page.close()

            # --- 5. Rapid double-click deduplication & mid-flight toggle-off ---
            midflight_page = context.new_page()
            attach_error_listener(midflight_page, "midflight-cancel")
            delayed_vowels_hits = {"count": 0}
            delayed_notes_hits = {"count": 0}

            def handle_delayed_vowels(route):
                delayed_vowels_hits["count"] += 1
                time.sleep(0.25)
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(vowels_data),
                )

            def handle_delayed_notes(route):
                delayed_notes_hits["count"] += 1
                time.sleep(0.25)
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(notes_data),
                )

            midflight_page.route("**/data/transcript-vowels.json", handle_delayed_vowels)
            midflight_page.route("**/data/transcript-notes.json", handle_delayed_notes)
            midflight_page.goto(url, wait_until="networkidle")
            midflight_page.wait_for_selector(".word")

            # 5a. Rapid double-click on vowels (on then off mid-flight)
            midflight_page.click("#toggle-vowels")
            midflight_page.wait_for_timeout(40)
            midflight_page.click("#toggle-vowels")
            midflight_page.wait_for_timeout(400)

            if delayed_vowels_hits["count"] != 1:
                failures.append(f"Expected 1 deduped vowels request, got {delayed_vowels_hits['count']}")
            if midflight_page.get_attribute("#toggle-vowels", "aria-pressed") != "false":
                failures.append("Toggling vowels off mid-flight was forced back on after fetch resolved")

            midflight_page.click("#toggle-vowels")
            midflight_page.wait_for_function(
                "() => document.getElementById('toggle-vowels').textContent === 'Vowels: Full'",
                timeout=5000,
            )
            midflight_page.wait_for_function(
                "() => document.getElementById('live-status').textContent === 'Full Arabic vowels enabled'",
                timeout=5000,
            )
            if delayed_vowels_hits["count"] != 1:
                failures.append(f"Expected cached vowels after mid-flight cancel, got {delayed_vowels_hits['count']} fetches")

            # 5b. Rapid double-click on notes (on then off mid-flight)
            midflight_page.click("#toggle-notes")
            midflight_page.wait_for_timeout(40)
            midflight_page.click("#toggle-notes")
            midflight_page.wait_for_timeout(400)

            if delayed_notes_hits["count"] != 1:
                failures.append(f"Expected 1 deduped notes request, got {delayed_notes_hits['count']}")
            if midflight_page.evaluate("() => document.body.classList.contains('show-notes')"):
                failures.append("Toggling notes off mid-flight was forced back on after fetch resolved")

            midflight_page.click("#toggle-notes")
            midflight_page.wait_for_function("() => document.body.classList.contains('show-notes')", timeout=5000)
            if delayed_notes_hits["count"] != 1:
                failures.append(f"Expected cached notes after mid-flight cancel, got {delayed_notes_hits['count']} fetches")
            if midflight_page.locator(".visual-note").count() != EXPECTED_ARABIC_NOTES:
                failures.append(
                    f"Expected {EXPECTED_ARABIC_NOTES} hydrated notes after mid-flight cancel, got {midflight_page.locator('.visual-note').count()}"
                )

            midflight_page.close()
            browser.close()
    finally:
        httpd.shutdown()

    if page_errors:
        for err in page_errors:
            failures.append(f"Uncaught pageerror: {err}")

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
