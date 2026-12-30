#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 2.4.3 (Focus Order) and
SC 2.4.7 (Focus Visible) when hiding loop bar controls in `.player-dock`.

Verifies that:
- Activating `#btn-loop-clear` with Enter in chunk loop mode and A-B pick modes
  (start & end) moves focus to `#btn-play-pause`, never drops to `BODY`,
  preserves `:focus-visible`, and does not shift transcript scroll position.
- Activating `#btn-loop-repick` with Enter in quote loop mode keeps `#loop-bar`
  visible, hides `#btn-loop-repick`, moves focus to `#btn-loop-clear` ("Cancel"),
  and preserves `:focus-visible`.
- Pressing Escape, R, or A while focused inside `#loop-bar` moves focus to
  `#btn-play-pause` with `:focus-visible` preserved.
- Global keyboard shortcuts continue to work after focus moves to `#btn-play-pause`.
- Closing `#loop-bar` while focus is outside `#loop-bar` (e.g. `#toggle-loop`)
  leaves focus untouched.

Usage:
  python3 tests/verify_loop_bar_focus.py
  python3 tests/verify_loop_bar_focus.py --screenshots-dir /tmp
"""

import argparse
import functools
import http.server
import os
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent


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


def get_focus_snapshot(page) -> dict:
    return page.evaluate(
        """() => {
          const el = document.activeElement;
          const loopBar = document.getElementById('loop-bar');
          const repick = document.getElementById('btn-loop-repick');
          const clearBtn = document.getElementById('btn-loop-clear');
          return {
            tag: el ? el.tagName : null,
            id: el ? el.id : null,
            text: el ? (el.textContent || '').trim() : null,
            focusVisible: Boolean(el && typeof el.matches === 'function' && el.matches(':focus-visible')),
            loopBarHidden: Boolean(loopBar && loopBar.hidden),
            repickHidden: Boolean(repick && repick.hidden),
            clearText: clearBtn ? (clearBtn.textContent || '').trim() : null,
            scrollY: window.scrollY,
          };
        }"""
    )


def focus_loop_button_via_keyboard(page, target_id: str):
    """Focus a button inside #loop-bar using Shift+Tab from #seek-slider so keyboard modality is active."""
    page.locator("#seek-slider").focus()
    for _ in range(4):
        page.keyboard.press("Shift+Tab")
        snap = get_focus_snapshot(page)
        if snap["id"] == target_id:
            return snap
    raise AssertionError(f"Could not reach #{target_id} via Shift+Tab from #seek-slider; active={snap}")


def pause_audio(page):
    page.evaluate(
        """() => {
          const audio = document.getElementById('audio-el');
          if (audio) {
            audio.muted = true;
            audio.pause();
          }
        }"""
    )


def assert_focus(failures: list, label: str, snap: dict, expected_id: str, expect_loop_bar_hidden: bool, expect_focus_visible: bool = True):
    if snap["tag"] == "BODY":
        failures.append(f"[{label}] Focus dropped to BODY (snapshot={snap})")
        return
    if snap["id"] != expected_id:
        failures.append(f"[{label}] Expected activeElement #{expected_id}, got #{snap['id']} <{snap['tag']}> (snapshot={snap})")
    if snap["loopBarHidden"] != expect_loop_bar_hidden:
        failures.append(f"[{label}] Expected loopBarHidden={expect_loop_bar_hidden}, got {snap['loopBarHidden']}")
    if expect_focus_visible and not snap["focusVisible"]:
        failures.append(f"[{label}] Expected :focus-visible on #{snap['id']}, got False (snapshot={snap})")


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    failures = []

    if screenshots_dir:
        screenshots_dir.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--autoplay-policy=no-user-gesture-required",
                ],
            )
            try:
                context = browser.new_context(
                    viewport={"width": 1280, "height": 800},
                    reduced_motion="reduce",
                )
                page = context.new_page()
                page.route("**://fonts.googleapis.com/**", lambda r: r.abort())
                page.route("**://fonts.gstatic.com/**", lambda r: r.abort())

                page.goto(url, wait_until="domcontentloaded")
                quote_btn_selector = '.segment-loop-btn[aria-label^="Loop Quran or Hadith quote"]'
                page.wait_for_selector(quote_btn_selector, timeout=5000)
                pause_audio(page)

                # Scroll down slightly so we can verify preventScroll keeps scrollY intact
                page.evaluate("() => window.scrollTo(0, 320)")
                page.wait_for_timeout(50)

                # 1. Chunk loop -> Enter on #btn-loop-clear -> #btn-play-pause
                page.click("#toggle-loop")
                pause_audio(page)
                before_clear = focus_loop_button_via_keyboard(page, "btn-loop-clear")
                assert_focus(failures, "chunk-loop pre-clear", before_clear, "btn-loop-clear", False)
                scroll_before = before_clear["scrollY"]
                page.keyboard.press("Enter")
                after_clear = get_focus_snapshot(page)
                assert_focus(failures, "chunk-loop Enter #btn-loop-clear", after_clear, "btn-play-pause", True)
                if abs(after_clear["scrollY"] - scroll_before) > 1.0:
                    failures.append(
                        f"[chunk-loop Enter #btn-loop-clear] Scroll shifted from {scroll_before} to {after_clear['scrollY']}"
                    )

                # Verify global keyboard shortcut works while focused on #btn-play-pause
                page.keyboard.press("a")
                after_a_shortcut = get_focus_snapshot(page)
                if after_a_shortcut["loopBarHidden"]:
                    failures.append("[post-redirect shortcut 'a'] Pressing 'a' on #btn-play-pause did not open pick mode")

                # 2. Pick mode (start) -> Enter on #btn-loop-clear ("Cancel") -> #btn-play-pause
                before_cancel_start = focus_loop_button_via_keyboard(page, "btn-loop-clear")
                assert_focus(failures, "pick-start pre-cancel", before_cancel_start, "btn-loop-clear", False)
                page.keyboard.press("Enter")
                after_cancel_start = get_focus_snapshot(page)
                assert_focus(failures, "pick-start Enter #btn-loop-clear", after_cancel_start, "btn-play-pause", True)

                # 3. Pick mode (end) -> Enter on #btn-loop-clear ("Cancel") -> #btn-play-pause
                page.click("#toggle-loop-range")
                page.locator(".word").first.click()
                pause_audio(page)
                before_cancel_end = focus_loop_button_via_keyboard(page, "btn-loop-clear")
                assert_focus(failures, "pick-end pre-cancel", before_cancel_end, "btn-loop-clear", False)
                page.keyboard.press("Enter")
                after_cancel_end = get_focus_snapshot(page)
                assert_focus(failures, "pick-end Enter #btn-loop-clear", after_cancel_end, "btn-play-pause", True)

                # 4. Quote loop -> Enter on #btn-loop-repick -> #btn-loop-clear ("Cancel")
                page.locator(quote_btn_selector).first.click()
                pause_audio(page)
                before_repick = focus_loop_button_via_keyboard(page, "btn-loop-repick")
                assert_focus(failures, "quote-loop pre-repick", before_repick, "btn-loop-repick", False)
                page.keyboard.press("Enter")
                after_repick = get_focus_snapshot(page)
                assert_focus(failures, "quote-loop Enter #btn-loop-repick", after_repick, "btn-loop-clear", False)
                if not after_repick["repickHidden"]:
                    failures.append("[quote-loop Enter #btn-loop-repick] Expected #btn-loop-repick to be hidden")
                if after_repick["clearText"] != "Cancel":
                    failures.append(f"[quote-loop Enter #btn-loop-repick] Expected clear button text 'Cancel', got {after_repick['clearText']!r}")
                if screenshots_dir:
                    page.screenshot(path=str(screenshots_dir / "loop_bar_focus_after_repick.png"), full_page=False)

                # 5. Follow-up Enter on #btn-loop-clear ("Cancel") -> #btn-play-pause
                page.keyboard.press("Enter")
                after_repick_cancel = get_focus_snapshot(page)
                assert_focus(failures, "repick-then-cancel Enter #btn-loop-clear", after_repick_cancel, "btn-play-pause", True)
                if screenshots_dir:
                    page.screenshot(path=str(screenshots_dir / "loop_bar_focus_after_clear.png"), full_page=False)

                # 6. Escape while focused on #btn-loop-clear (chunk loop) -> #btn-play-pause
                page.click("#toggle-loop")
                pause_audio(page)
                focus_loop_button_via_keyboard(page, "btn-loop-clear")
                page.keyboard.press("Escape")
                after_esc_clear = get_focus_snapshot(page)
                assert_focus(failures, "chunk-loop Escape on #btn-loop-clear", after_esc_clear, "btn-play-pause", True)

                # 7. Escape while focused on #btn-loop-repick (quote loop) -> #btn-play-pause
                page.locator(quote_btn_selector).first.click()
                pause_audio(page)
                focus_loop_button_via_keyboard(page, "btn-loop-repick")
                page.keyboard.press("Escape")
                after_esc_repick = get_focus_snapshot(page)
                assert_focus(failures, "quote-loop Escape on #btn-loop-repick", after_esc_repick, "btn-play-pause", True)

                # 8. Shortcut 'r' while focused on #btn-loop-clear (chunk loop) -> #btn-play-pause
                page.click("#toggle-loop")
                pause_audio(page)
                focus_loop_button_via_keyboard(page, "btn-loop-clear")
                page.keyboard.press("r")
                after_r = get_focus_snapshot(page)
                assert_focus(failures, "chunk-loop shortcut 'r' on #btn-loop-clear", after_r, "btn-play-pause", True)

                # 9. Shortcut 'a' while focused on #btn-loop-clear (pick mode) -> #btn-play-pause
                page.click("#toggle-loop-range")
                focus_loop_button_via_keyboard(page, "btn-loop-clear")
                page.keyboard.press("a")
                after_a = get_focus_snapshot(page)
                assert_focus(failures, "pick-mode shortcut 'a' on #btn-loop-clear", after_a, "btn-play-pause", True)

                # 10. Focus outside #loop-bar (#toggle-loop) stays untouched when closing loop bar
                page.locator("#toggle-loop").focus()
                page.keyboard.press("Enter")  # activate chunk loop
                pause_audio(page)
                page.keyboard.press("Enter")  # deactivate chunk loop while focused on #toggle-loop
                after_outside = get_focus_snapshot(page)
                assert_focus(
                    failures,
                    "outside #loop-bar #toggle-loop Enter",
                    after_outside,
                    "toggle-loop",
                    True,
                    expect_focus_visible=False,
                )

                context.close()
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    if failures:
        print("FAILED loop bar focus verification:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("PASSED loop bar focus verification (10/10 scenarios passed)")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verify keyboard focus redirect when hiding loop bar controls.")
    parser.add_argument("--screenshots-dir", type=Path, default=None, help="Optional directory to save verification screenshots.")
    args = parser.parse_args()
    sys.exit(run_suite(args.screenshots_dir))


if __name__ == "__main__":
    main()
