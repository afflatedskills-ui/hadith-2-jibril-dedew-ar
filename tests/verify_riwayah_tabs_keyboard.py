#!/usr/bin/env python3
"""
Playwright regression check for WAI-ARIA APG Tabs keyboard navigation on Hadith 4.

Verifies WCAG 2.2 SC 2.1.1 (Keyboard) and SC 4.1.2 (Name, Role, Value) for the
Dorar narrations tablist (`hadith-4/index.html`):
  - Initial roving `tabindex` (`0` on selected tab, `-1` on inactive tabs)
  - `ArrowRight` and `ArrowLeft` movement with wrap-around and automatic activation
  - `Home` and `End` selection without scrolling the page
  - Modified key presses (e.g. `Shift+ArrowRight`) are ignored by the tablist
  - Single-stop `Tab` exit from the tablist and `Shift+Tab` return to the active tab
  - Mouse click updates `aria-selected`, roving `tabindex`, and panel `hidden` state
  - Global `ArrowLeft` / `ArrowRight` audio seeking is skipped inside `[role="tablist"]`
    and preserved outside `[role="tablist"]`

Usage:
  python3 tests/verify_riwayah_tabs_keyboard.py
  python3 tests/verify_riwayah_tabs_keyboard.py --screenshots-dir /tmp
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

TAB_PANEL_PAIRS = [
    ("tab-bukhari", "panel-bukhari"),
    ("tab-muslim", "panel-muslim"),
    ("tab-jami", "panel-jami"),
]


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


def read_tab_state(page) -> dict:
    return page.evaluate(
        """() => {
          const active = document.activeElement;
          const tabs = Array.from(document.querySelectorAll('.riwayah-tab')).map((t) => ({
            id: t.id,
            ariaSelected: t.getAttribute('aria-selected'),
            tabIndex: t.getAttribute('tabindex'),
            ariaControls: t.getAttribute('aria-controls'),
          }));
          const panels = Array.from(document.querySelectorAll('.riwayah-panel')).map((p) => ({
            id: p.id,
            hidden: p.hidden,
          }));
          const audio = document.getElementById('audio-el');
          return {
            activeId: active ? active.id : null,
            activeTag: active ? active.tagName : null,
            activeInTablist: Boolean(active && active.closest('[role="tablist"]')),
            tabs,
            panels,
            scrollY: window.scrollY,
            audioCurrentTime: audio ? audio.currentTime : null,
            audioReadyState: audio ? audio.readyState : null,
          };
        }"""
    )


def assert_selected(state: dict, expected_tab_id: str, step: str, failures: list, check_focus: bool = True):
    if check_focus and state["activeId"] != expected_tab_id:
        failures.append(f"[{step}] Expected focus on #{expected_tab_id}, got #{state['activeId']!r}")

    expected_panel_id = dict(TAB_PANEL_PAIRS)[expected_tab_id]

    for tab in state["tabs"]:
        is_expected = tab["id"] == expected_tab_id
        want_selected = "true" if is_expected else "false"
        want_tabindex = "0" if is_expected else "-1"
        if tab["ariaSelected"] != want_selected:
            failures.append(
                f"[{step}] #{tab['id']} aria-selected={tab['ariaSelected']!r}, expected {want_selected!r}"
            )
        if tab["tabIndex"] != want_tabindex:
            failures.append(
                f"[{step}] #{tab['id']} tabindex={tab['tabIndex']!r}, expected {want_tabindex!r}"
            )

    for panel in state["panels"]:
        want_hidden = panel["id"] != expected_panel_id
        if panel["hidden"] != want_hidden:
            failures.append(
                f"[{step}] #{panel['id']} hidden={panel['hidden']!r}, expected {want_hidden!r}"
            )


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/hadith-4/index.html"
    failures = []
    checks = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
            )
            context = browser.new_context(
                viewport={"width": 1280, "height": 800},
                reduced_motion="reduce",
            )
            page = context.new_page()
            page.goto(url, wait_until="networkidle")
            page.wait_for_selector("#tab-bukhari")

            # Load audio metadata so we can verify seekRelative behavior reliably
            page.evaluate(
                """() => new Promise((resolve) => {
                  const audio = document.getElementById('audio-el');
                  audio.muted = true;
                  if (audio.readyState >= 1) {
                    audio.currentTime = 20;
                    resolve();
                    return;
                  }
                  const onReady = () => {
                    audio.currentTime = 20;
                    resolve();
                  };
                  audio.addEventListener('loadedmetadata', onReady, { once: true });
                  audio.addEventListener('error', () => resolve(), { once: true });
                  audio.load();
                })"""
            )
            page.wait_for_timeout(150)

            # 1. Verify initial roving tabindex & ARIA/panel states
            st = read_tab_state(page)
            assert_selected(st, "tab-bukhari", "initial", failures, check_focus=False)
            checks.append({"step": "initial", "ok": len(failures) == 0})

            # Scroll tablist into view and focus first tab
            page.locator(".dorar-section").scroll_into_view_if_needed()
            page.locator("#tab-bukhari").focus()
            page.wait_for_timeout(100)
            audio_before_tabs = read_tab_state(page)["audioCurrentTime"]

            # 2. ArrowRight navigation + wrap-around
            for step, expected_id in [
                ("arrow-right-1", "tab-muslim"),
                ("arrow-right-2", "tab-jami"),
                ("arrow-right-wrap", "tab-bukhari"),
            ]:
                page.keyboard.press("ArrowRight")
                st = read_tab_state(page)
                assert_selected(st, expected_id, step, failures)
                if audio_before_tabs is not None and abs(st["audioCurrentTime"] - audio_before_tabs) > 0.25:
                    failures.append(
                        f"[{step}] Audio seeked while in tablist: {audio_before_tabs} -> {st['audioCurrentTime']}"
                    )
                checks.append({"step": step, "activeId": st["activeId"]})

            # Capture screenshot with keyboard focus on #tab-muslim
            if screenshots_dir is not None:
                page.keyboard.press("ArrowRight")
                page.wait_for_timeout(100)
                shot_path = screenshots_dir / "hadith4_riwayah_tabs_keyboard_focus.png"
                page.screenshot(path=str(shot_path), full_page=False)
                # Return to #tab-bukhari for remaining checks
                page.keyboard.press("ArrowLeft")
                page.wait_for_timeout(50)

            # 3. ArrowLeft navigation + wrap-around
            for step, expected_id in [
                ("arrow-left-wrap", "tab-jami"),
                ("arrow-left-2", "tab-muslim"),
                ("arrow-left-3", "tab-bukhari"),
            ]:
                page.keyboard.press("ArrowLeft")
                st = read_tab_state(page)
                assert_selected(st, expected_id, step, failures)
                if audio_before_tabs is not None and abs(st["audioCurrentTime"] - audio_before_tabs) > 0.25:
                    failures.append(
                        f"[{step}] Audio seeked while in tablist: {audio_before_tabs} -> {st['audioCurrentTime']}"
                    )
                checks.append({"step": step, "activeId": st["activeId"]})

            # 4. End and Home keys select last/first tab without scrolling the page
            scroll_before_end = read_tab_state(page)["scrollY"]
            page.keyboard.press("End")
            page.wait_for_timeout(50)
            st = read_tab_state(page)
            assert_selected(st, "tab-jami", "end-key", failures)
            if abs(st["scrollY"] - scroll_before_end) > 1.0:
                failures.append(
                    f"[end-key] Page scrolled on End key: {scroll_before_end} -> {st['scrollY']}"
                )
            checks.append({"step": "end-key", "activeId": st["activeId"], "scrollDelta": st["scrollY"] - scroll_before_end})

            scroll_before_home = st["scrollY"]
            page.keyboard.press("Home")
            page.wait_for_timeout(50)
            st = read_tab_state(page)
            assert_selected(st, "tab-bukhari", "home-key", failures)
            if abs(st["scrollY"] - scroll_before_home) > 1.0:
                failures.append(
                    f"[home-key] Page scrolled on Home key: {scroll_before_home} -> {st['scrollY']}"
                )
            checks.append({"step": "home-key", "activeId": st["activeId"], "scrollDelta": st["scrollY"] - scroll_before_home})

            # 5. Modifier keys are ignored by tablist
            page.keyboard.press("Shift+ArrowRight")
            st = read_tab_state(page)
            assert_selected(st, "tab-bukhari", "shift-arrow-right-ignored", failures)
            checks.append({"step": "shift-arrow-right-ignored", "activeId": st["activeId"]})

            # 6. Single-stop Tab exit and Shift+Tab return to active tab
            page.keyboard.press("ArrowRight")  # select #tab-muslim
            st_mid = read_tab_state(page)
            assert_selected(st_mid, "tab-muslim", "select-muslim-before-tab", failures)

            page.keyboard.press("Tab")
            st_after_tab = read_tab_state(page)
            if st_after_tab["activeInTablist"]:
                failures.append(
                    f"[tab-exit] Expected Tab to exit tablist in one stop, still inside on #{st_after_tab['activeId']!r}"
                )
            checks.append({"step": "tab-exit", "activeId": st_after_tab["activeId"], "inTablist": st_after_tab["activeInTablist"]})

            page.keyboard.press("Shift+Tab")
            st_after_shift_tab = read_tab_state(page)
            assert_selected(st_after_shift_tab, "tab-muslim", "shift-tab-return", failures)
            checks.append({"step": "shift-tab-return", "activeId": st_after_shift_tab["activeId"]})

            # 7. Mouse click keeps aria-selected, tabindex, and panel hidden in sync
            page.locator("#tab-jami").click()
            st_click = read_tab_state(page)
            assert_selected(st_click, "tab-jami", "mouse-click", failures, check_focus=False)
            checks.append({"step": "mouse-click", "activeId": st_click["activeId"]})

            # 8. Preserved global ArrowRight / ArrowLeft audio seeking outside tablist
            page.locator("#btn-play-pause").focus()
            st_before_seek = read_tab_state(page)
            if st_before_seek["audioReadyState"] is not None and st_before_seek["audioReadyState"] >= 1:
                t0 = st_before_seek["audioCurrentTime"]
                page.keyboard.press("ArrowRight")
                page.wait_for_timeout(100)
                t_fwd = read_tab_state(page)["audioCurrentTime"]
                if abs((t_fwd - t0) - 5.0) > 0.5:
                    failures.append(
                        f"[outside-arrow-right] Expected +5s seek from {t0:.2f}s, got {t_fwd:.2f}s"
                    )
                page.keyboard.press("ArrowLeft")
                page.wait_for_timeout(100)
                t_back = read_tab_state(page)["audioCurrentTime"]
                if abs((t_back - t_fwd) + 5.0) > 0.5:
                    failures.append(
                        f"[outside-arrow-left] Expected -5s seek from {t_fwd:.2f}s, got {t_back:.2f}s"
                    )
                checks.append({"step": "outside-audio-seek", "t0": round(t0, 2), "tFwd": round(t_fwd, 2), "tBack": round(t_back, 2)})
            else:
                failures.append("[outside-audio-seek] Audio metadata did not load; could not verify outside arrow seeking")

            context.close()
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("RIWAYAH_TABS_KEYBOARD_SUMMARY=" + json.dumps(checks, indent=2))
    if failures:
        print("RIWAYAH_TABS_KEYBOARD_FAILURES:")
        for f in failures:
            print("  -", f)
        return 1

    print("ALL_RIWAYAH_TABS_KEYBOARD_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots-dir", type=str, default=None)
    args = parser.parse_args()
    screenshots_dir = Path(args.screenshots_dir) if args.screenshots_dir else None
    sys.exit(run_suite(screenshots_dir=screenshots_dir))


if __name__ == "__main__":
    main()
