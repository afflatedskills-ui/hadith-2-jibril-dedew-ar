#!/usr/bin/env python3
"""
Playwright regression check for prefers-reduced-motion support:
- WCAG 2.2 SC 2.3.3 Animation from Interactions (Level AAA)
- WCAG 2.2 Technique C39 Using the CSS prefers-reduced-motion query to prevent motion

Verifies:
1. Under reduced_motion="reduce":
   - html computed scrollBehavior is "auto"
   - All 7 interactive component selectors (.chip, .segment-card, .segment-play-btn,
     .segment-loop-btn, .word, .player-alert-btn, .dock-action-btn) have 0s transition duration
   - Chunk navigation scrollIntoView() calls pass behavior: "auto"
   - Playback auto-scroll scrollIntoView() call on .word passes behavior: "auto"
   - Active states (borders, colors, aria-pressed, .is-active) remain intact
2. Dynamic emulate_media toggle without page reload:
   - Toggling to reduced_motion="no-preference" restores smooth scrolling and 80ms-160ms transitions
   - Toggling back to reduced_motion="reduce" restores auto scrolling and 0s transitions
3. Fresh context with reduced_motion="no-preference":
   - Preserves smooth scrolling and 80ms-160ms transitions for default users
4. Legacy/headless fallback when window.matchMedia is undefined:
   - Loads cleanly with zero page errors and safely falls back to behavior: "smooth"

Usage:
  python3 tests/verify_reduced_motion.py
  python3 tests/verify_reduced_motion.py --screenshots-dir /tmp
"""

import argparse
import functools
import http.server
import json
import os
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent

EXPECTED_DEFAULT_TRANSITIONS = {
    ".chip": 0.14,
    ".segment-card": 0.16,
    ".segment-play-btn": 0.14,
    ".segment-loop-btn": 0.14,
    ".word": 0.08,
    ".player-alert-btn": 0.14,
    ".dock-action-btn": 0.14,
}


class RangeHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            return super().send_head()
        ctype = self.guess_type(path)
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404, "File not found")
            return None
        fs = os.fstat(f.fileno())
        file_len = fs[6]
        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            try:
                spec = range_header.replace("bytes=", "").split(",")[0].strip()
                start_s, end_s = spec.split("-")
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else file_len - 1
                end = min(end, file_len - 1)
                if start > end or start >= file_len:
                    f.close()
                    self.send_error(416, "Requested Range Not Satisfiable")
                    return None
                self.send_response(206)
                self.send_header("Content-type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_len}")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                f.seek(start)
                self._range_remaining = end - start + 1
                return f
            except Exception:
                pass
        self._range_remaining = None
        self.send_response(200)
        self.send_header("Content-type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(file_len))
        self.end_headers()
        return f

    def copyfile(self, source, outputfile):
        remaining = getattr(self, "_range_remaining", None)
        try:
            if remaining is None:
                super().copyfile(source, outputfile)
            else:
                buf_size = 64 * 1024
                while remaining > 0:
                    chunk = source.read(min(buf_size, remaining))
                    if not chunk:
                        break
                    outputfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


class ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_static_server(directory: Path):
    handler = functools.partial(RangeHTTPRequestHandler, directory=str(directory))
    httpd = ThreadingTCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


SCROLL_SPY_INIT_SCRIPT = """
(() => {
  window.__scrollCalls = [];
  const origScrollIntoView = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = function(arg) {
    window.__scrollCalls.push({
      tag: this.tagName,
      className: typeof this.className === "string" ? this.className : "",
      id: this.id || "",
      arg: arg && typeof arg === "object" ? { ...arg } : arg,
    });
    return origScrollIntoView.apply(this, arguments);
  };
})();
"""


def parse_max_duration_seconds(duration_str: str) -> float:
    parts = [p.strip() for p in duration_str.split(",") if p.strip()]
    vals = []
    for part in parts:
        if part.endswith("ms"):
            vals.append(float(part[:-2]) / 1000.0)
        elif part.endswith("s"):
            vals.append(float(part[:-1]))
    return max(vals) if vals else 0.0


def assert_css_motion_state(page, expect_reduced: bool, label: str):
    result = page.evaluate(
        """(selectors) => {
          const htmlStyle = getComputedStyle(document.documentElement);
          const transitions = {};
          for (const sel of selectors) {
            const el = document.querySelector(sel);
            if (!el) {
              transitions[sel] = null;
              continue;
            }
            const cs = getComputedStyle(el);
            transitions[sel] = {
              duration: cs.transitionDuration,
              property: cs.transitionProperty,
            };
          }
          return {
            scrollBehavior: htmlStyle.scrollBehavior,
            transitions,
          };
        }""",
        list(EXPECTED_DEFAULT_TRANSITIONS.keys()),
    )

    expected_scroll = "auto" if expect_reduced else "smooth"
    assert result["scrollBehavior"] == expected_scroll, (
        f"[{label}] Expected html scrollBehavior={expected_scroll!r}, got {result['scrollBehavior']!r}"
    )

    for sel, expected_sec in EXPECTED_DEFAULT_TRANSITIONS.items():
        info = result["transitions"][sel]
        assert info is not None, f"[{label}] Selector {sel!r} not found in DOM"
        actual_sec = parse_max_duration_seconds(info["duration"])
        if expect_reduced:
            assert actual_sec == 0.0, (
                f"[{label}] Expected {sel!r} transitionDuration=0s under reduced motion, "
                f"got {info['duration']!r} (property={info['property']!r})"
            )
        else:
            assert abs(actual_sec - expected_sec) < 1e-4, (
                f"[{label}] Expected {sel!r} transitionDuration={expected_sec}s under default motion, "
                f"got {info['duration']!r}"
            )


def clear_scroll_calls(page):
    page.evaluate("() => { window.__scrollCalls = []; }")


def get_scroll_calls(page):
    return page.evaluate("() => window.__scrollCalls")


def trigger_chunk_navigation_and_assert(page, chunk_index: int, expected_behavior: str, label: str):
    clear_scroll_calls(page)
    page.locator(".chunk-pill").nth(chunk_index).click()
    page.wait_for_timeout(120)
    calls = get_scroll_calls(page)
    pill_calls = [
        c
        for c in calls
        if "chunk-pill" in c["className"]
        and isinstance(c["arg"], dict)
        and c["arg"].get("inline") == "center"
    ]
    card_calls = [c for c in calls if "segment-card" in c["className"]]
    assert pill_calls, f"[{label}] Expected setActiveSegment scrollIntoView call on .chunk-pill, got {calls}"
    assert card_calls, f"[{label}] Expected scrollIntoView call on .segment-card, got {calls}"
    for call in pill_calls + card_calls:
        arg = call["arg"]
        assert isinstance(arg, dict) and arg.get("behavior") == expected_behavior, (
            f"[{label}] Expected behavior={expected_behavior!r} for {call['className']!r}, got {call}"
        )
    if expected_behavior == "auto":
        smooth_calls = [
            c for c in calls if isinstance(c["arg"], dict) and c["arg"].get("behavior") == "smooth"
        ]
        assert not smooth_calls, f"[{label}] Unexpected smooth scrollIntoView calls under reduced motion: {smooth_calls}"


def get_segment_word_timestamps(seg_idx: int = 8) -> tuple[float, float]:
    transcript = json.loads((REPO_ROOT / "data" / "transcript.json").read_text(encoding="utf-8"))
    word_times = [
        float(token["s"]) + 0.05
        for token in transcript["segments"][seg_idx]["ar"]
        if token.get("t") == "w" and isinstance(token.get("s"), (int, float))
    ]
    assert len(word_times) >= 4, f"Expected at least 4 words in segment {seg_idx}"
    return word_times[0], word_times[3]


def trigger_playback_autoscroll_and_assert(page, expected_behavior: str, label: str, seg_idx: int = 8):
    # First activate the segment, then scroll away to the top so a later word in the same
    # segment is off-screen, ensuring updateSpokenStyling() triggers word-level auto-scroll.
    first_time, later_time = get_segment_word_timestamps(seg_idx)
    page.evaluate(
        """(firstTime) => {
          const audio = document.getElementById("audio-el");
          Object.defineProperty(audio, "paused", { configurable: true, get: () => false });
          Object.defineProperty(audio, "readyState", { configurable: true, get: () => 4 });
          audio.currentTime = firstTime;
          audio.dispatchEvent(new Event("timeupdate"));
        }""",
        first_time,
    )
    page.wait_for_timeout(80)
    clear_scroll_calls(page)
    page.evaluate(
        """(laterTime) => {
          const audio = document.getElementById("audio-el");
          window.scrollTo({ top: 0, behavior: "instant" });
          audio.currentTime = laterTime;
          audio.dispatchEvent(new Event("timeupdate"));
        }""",
        later_time,
    )
    page.wait_for_timeout(120)
    calls = get_scroll_calls(page)
    word_calls = [c for c in calls if "word" in c["className"].split()]
    assert word_calls, f"[{label}] Expected playback auto-scroll on .word, got {calls}"
    for call in word_calls:
        arg = call["arg"]
        assert isinstance(arg, dict) and arg.get("behavior") == expected_behavior, (
            f"[{label}] Expected playback auto-scroll behavior={expected_behavior!r} on .word, got {call}"
        )

    # Restore audio.paused / readyState overrides so subsequent steps behave normally
    page.evaluate(
        """() => {
          const audio = document.getElementById("audio-el");
          delete audio.paused;
          delete audio.readyState;
          audio.pause();
        }"""
    )


def verify_all(screenshots_dir: Path | None):
    httpd, port = start_static_server(REPO_ROOT)
    base_url = f"http://127.0.0.1:{port}/"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)

            # 1. Reduced-motion context + live dynamic toggle
            ctx_reduced = browser.new_context(
                viewport={"width": 1280, "height": 800},
                reduced_motion="reduce",
            )
            ctx_reduced.add_init_script(SCROLL_SPY_INIT_SCRIPT)
            page = ctx_reduced.new_page()
            errors = []
            page.on("pageerror", lambda err: errors.append(str(err)))

            page.goto(base_url, wait_until="networkidle")
            page.wait_for_selector(".segment-card .word", timeout=10000)

            assert_css_motion_state(page, expect_reduced=True, label="initial reduced_motion=reduce")
            trigger_chunk_navigation_and_assert(page, 5, "auto", label="initial reduced chunk nav")
            trigger_playback_autoscroll_and_assert(page, "auto", label="initial reduced playback auto-scroll")

            # Verify active state visual feedback remains intact under reduced motion
            page.locator("#toggle-vowels").click()
            assert page.locator("#toggle-vowels").get_attribute("aria-pressed") == "true"
            assert page.locator(".chunk-pill.is-active").count() == 1
            assert page.locator(".segment-card.is-active").count() == 1

            if screenshots_dir:
                screenshots_dir.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(screenshots_dir / "reduced_motion_active.png"))

            # 2. Dynamic toggle to no-preference without reload
            page.emulate_media(reduced_motion="no-preference")
            page.wait_for_timeout(80)
            assert_css_motion_state(page, expect_reduced=False, label="dynamic toggle to no-preference")
            trigger_chunk_navigation_and_assert(page, 2, "smooth", label="dynamic no-preference chunk nav")
            trigger_playback_autoscroll_and_assert(page, "smooth", label="dynamic no-preference playback auto-scroll")

            # 3. Dynamic toggle back to reduce without reload
            page.emulate_media(reduced_motion="reduce")
            page.wait_for_timeout(80)
            assert_css_motion_state(page, expect_reduced=True, label="dynamic toggle back to reduce")
            trigger_chunk_navigation_and_assert(page, 7, "auto", label="dynamic reduce chunk nav")
            trigger_playback_autoscroll_and_assert(page, "auto", label="dynamic reduce playback auto-scroll")

            assert not errors, f"Uncaught page errors in reduced-motion context: {errors}"
            ctx_reduced.close()

            # 4. Fresh default context (reduced_motion="no-preference")
            ctx_default = browser.new_context(
                viewport={"width": 1280, "height": 800},
                reduced_motion="no-preference",
            )
            ctx_default.add_init_script(SCROLL_SPY_INIT_SCRIPT)
            page_default = ctx_default.new_page()
            default_errors = []
            page_default.on("pageerror", lambda err: default_errors.append(str(err)))

            page_default.goto(base_url, wait_until="networkidle")
            page_default.wait_for_selector(".segment-card .word", timeout=10000)

            assert_css_motion_state(page_default, expect_reduced=False, label="fresh no-preference")
            trigger_chunk_navigation_and_assert(page_default, 4, "smooth", label="fresh no-preference chunk nav")
            trigger_playback_autoscroll_and_assert(
                page_default, "smooth", label="fresh no-preference playback auto-scroll"
            )
            assert not default_errors, f"Uncaught page errors in default context: {default_errors}"
            ctx_default.close()

            # 5. Legacy/headless fallback when window.matchMedia is undefined
            ctx_legacy = browser.new_context(viewport={"width": 1280, "height": 800})
            ctx_legacy.add_init_script("window.matchMedia = undefined;")
            ctx_legacy.add_init_script(SCROLL_SPY_INIT_SCRIPT)
            page_legacy = ctx_legacy.new_page()
            legacy_errors = []
            page_legacy.on("pageerror", lambda err: legacy_errors.append(str(err)))

            page_legacy.goto(base_url, wait_until="networkidle")
            page_legacy.wait_for_selector(".segment-card .word", timeout=10000)
            trigger_chunk_navigation_and_assert(page_legacy, 3, "smooth", label="legacy matchMedia undefined")
            assert not legacy_errors, f"Uncaught page errors when matchMedia is undefined: {legacy_errors}"
            ctx_legacy.close()

            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("PASS: All prefers-reduced-motion checks succeeded.")


def main():
    parser = argparse.ArgumentParser(description="Verify prefers-reduced-motion support.")
    parser.add_argument(
        "--screenshots-dir",
        type=Path,
        default=None,
        help="Optional directory to save verification screenshots.",
    )
    args = parser.parse_args()
    verify_all(args.screenshots_dir)


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
