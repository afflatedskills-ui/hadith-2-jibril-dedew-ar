#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 4.1.3 Status Messages:
- Transcript HTTP 500 error rendering, role="alert" announcement, focus preservation, and Retry recovery
- Transcript loaded status announcement in #live-status (role="status")
- Audio HTTP 404 on Play or Chunk 2 click: #player-alert (role="alert") with Retry/Dismiss,
  pendingSeekHandler cleanup, no snap-back of #active-chunk-badge to Chunk 1 / 16
- Audio Retry recovery starting playback at requested Chunk 2 timestamp and clearing alert
- Repeated identical polite announcements (pressing Q twice on Chunk 1) clearing and rewriting #live-status
- Rapid chunk switching during audio load producing zero false AbortError alerts
- Light & dark theme WCAG AA contrast (>= 4.5:1) and 320px narrow viewport reflow with alert banner

Usage:
  python3 tests/verify_status_alerts.py
  python3 tests/verify_status_alerts.py --screenshot-dir /tmp/alert-screenshots
"""

import argparse
import functools
import http.server
import json
import os
import re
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


def parse_rgb(color_str: str) -> tuple[int, int, int]:
    m = re.match(r"rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)", color_str)
    if not m:
        raise ValueError(f"Cannot parse color: {color_str}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(c1: str, c2: str) -> float:
    l1 = relative_luminance(parse_rgb(c1))
    l2 = relative_luminance(parse_rgb(c2))
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


LIVE_REGION_OBSERVER_SCRIPT = """
(() => {
  window.__liveStatusHistory = [];
  window.__playerAlertHistory = [];
  window.__loadedMetadataListenerCount = 0;

  const origAdd = EventTarget.prototype.addEventListener;
  const origRemove = EventTarget.prototype.removeEventListener;
  const trackedListeners = new Set();

  EventTarget.prototype.addEventListener = function(type, listener, options) {
    if (this && this.id === 'audio-el' && type === 'loadedmetadata' && options && options.once) {
      trackedListeners.add(listener);
      window.__loadedMetadataListenerCount = trackedListeners.size;
    }
    return origAdd.call(this, type, listener, options);
  };
  EventTarget.prototype.removeEventListener = function(type, listener, options) {
    if (this && this.id === 'audio-el' && type === 'loadedmetadata') {
      trackedListeners.delete(listener);
      window.__loadedMetadataListenerCount = trackedListeners.size;
    }
    return origRemove.call(this, type, listener, options);
  };

  window.addEventListener('DOMContentLoaded', () => {
    const ls = document.getElementById('live-status');
    if (ls) {
      new MutationObserver(() => {
        window.__liveStatusHistory.push({
          text: ls.textContent,
          t: performance.now(),
        });
      }).observe(ls, { childList: true, characterData: true, subtree: true });
    }
    const pa = document.getElementById('player-alert-text');
    if (pa) {
      new MutationObserver(() => {
        window.__playerAlertHistory.push({
          text: pa.textContent,
          hidden: document.getElementById('player-alert').hidden,
          t: performance.now(),
        });
      }).observe(pa, { childList: true, characterData: true, subtree: true });
    }
  });
})();
"""


def run_suite(screenshot_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    failures = []

    if screenshot_dir:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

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
                # --------------------------------------------------------------
                # Scenario 1 & 2: Transcript HTTP 500 -> Retry -> 16 chunks load
                # --------------------------------------------------------------
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()
                page.add_init_script(LIVE_REGION_OBSERVER_SCRIPT)
                page.route("**://fonts.googleapis.com/**", lambda r: r.abort())
                page.route("**://fonts.gstatic.com/**", lambda r: r.abort())

                fail_transcript = {"active": True}

                def handle_transcript(route):
                    if fail_transcript["active"]:
                        route.fulfill(status=500, content_type="text/plain", body="Internal Server Error")
                    else:
                        route.continue_()

                page.route("**/data/transcript.json", handle_transcript)
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_selector(".transcript-retry-btn", timeout=5000)
                page.wait_for_timeout(100)

                s1 = page.evaluate(
                    """() => {
                      const ls = document.getElementById('live-status');
                      const alertEl = document.getElementById('player-alert');
                      const alertText = document.getElementById('player-alert-text');
                      const alertRetry = document.getElementById('btn-alert-retry');
                      const alertDismiss = document.getElementById('btn-alert-dismiss');
                      const inlineErr = document.querySelector('.transcript-error');
                      const inlineRetry = document.querySelector('.transcript-retry-btn');
                      const active = document.activeElement;
                      return {
                        liveStatusRole: ls ? ls.getAttribute('role') : null,
                        liveStatusPolite: ls ? ls.getAttribute('aria-live') : null,
                        alertRole: alertEl ? alertEl.getAttribute('role') : null,
                        alertAtomic: alertEl ? alertEl.getAttribute('aria-atomic') : null,
                        alertHidden: alertEl ? alertEl.hidden : null,
                        alertText: alertText ? alertText.textContent : '',
                        alertRetryHidden: alertRetry ? alertRetry.hidden : null,
                        alertDismissHidden: alertDismiss ? alertDismiss.hidden : null,
                        hasInlineErr: Boolean(inlineErr),
                        hasInlineRetry: Boolean(inlineRetry),
                        focusInAlert: Boolean(active && alertEl && alertEl.contains(active)),
                        focusInLiveStatus: Boolean(active && ls && ls.contains(active)),
                      };
                    }"""
                )

                if s1["liveStatusRole"] != "status" or s1["liveStatusPolite"] != "polite":
                    failures.append(f"[S1] #live-status ARIA attributes invalid: {s1}")
                if s1["alertRole"] != "alert" or s1["alertAtomic"] != "true":
                    failures.append(f"[S1] #player-alert ARIA attributes invalid: {s1}")
                if s1["alertHidden"] or "500" not in s1["alertText"]:
                    failures.append(f"[S1] #player-alert should be visible with 500 error: {s1}")
                if s1["alertRetryHidden"] or s1["alertDismissHidden"]:
                    failures.append(f"[S1] #player-alert Retry/Dismiss buttons should be visible: {s1}")
                if not s1["hasInlineErr"] or not s1["hasInlineRetry"]:
                    failures.append(f"[S1] Inline transcript error with Retry button missing: {s1}")
                if s1["focusInAlert"] or s1["focusInLiveStatus"]:
                    failures.append(f"[S1] Focus must NOT move to live regions: {s1}")

                if screenshot_dir:
                    page.screenshot(path=str(screenshot_dir / "transcript-500-alert.png"))

                # Restore transcript.json and click inline Retry
                fail_transcript["active"] = False
                page.click(".transcript-retry-btn")
                page.wait_for_selector(".segment-card", timeout=5000)
                page.wait_for_timeout(120)

                s2 = page.evaluate(
                    """() => ({
                      chunkCount: document.querySelectorAll('.segment-card').length,
                      alertHidden: document.getElementById('player-alert').hidden,
                      liveStatusText: document.getElementById('live-status').textContent,
                    })"""
                )
                if s2["chunkCount"] != 16:
                    failures.append(f"[S2] Expected 16 chunks after Retry, got {s2['chunkCount']}")
                if not s2["alertHidden"]:
                    failures.append(f"[S2] #player-alert should be hidden after transcript Retry: {s2}")
                if s2["liveStatusText"] != "Transcript loaded, 16 chunks ready":
                    failures.append(f"[S2] Unexpected #live-status after load: {s2['liveStatusText']!r}")

                # --------------------------------------------------------------
                # Scenario 3 & 4: Audio HTTP 404 on Chunk 2 -> Retry recovery
                # --------------------------------------------------------------
                fail_audio = {"active": True}

                def handle_audio(route):
                    if fail_audio["active"]:
                        route.fulfill(status=404, content_type="text/plain", body="Not Found")
                    else:
                        route.continue_()

                page.route("**/audio/part1.mp3", handle_audio)
                page.evaluate("() => { document.getElementById('audio-el').muted = true; }")

                # Click Chunk 2 pill (index 1)
                page.locator(".chunk-pill").nth(1).click()
                page.wait_for_function(
                    "() => !document.getElementById('player-alert').hidden",
                    timeout=5000,
                )
                page.wait_for_timeout(150)

                s3 = page.evaluate(
                    """() => {
                      const alertEl = document.getElementById('player-alert');
                      const alertText = document.getElementById('player-alert-text');
                      const retryBtn = document.getElementById('btn-alert-retry');
                      const dismissBtn = document.getElementById('btn-alert-dismiss');
                      const badge = document.getElementById('active-chunk-badge');
                      const active = document.activeElement;
                      const style = getComputedStyle(alertEl);
                      const textStyle = getComputedStyle(alertText);
                      const retryStyle = getComputedStyle(retryBtn);
                      const dismissStyle = getComputedStyle(dismissBtn);
                      return {
                        alertHidden: alertEl.hidden,
                        alertText: alertText.textContent,
                        retryHidden: retryBtn.hidden,
                        dismissHidden: dismissBtn.hidden,
                        badgeText: badge.textContent,
                        pendingSeekListeners: window.__loadedMetadataListenerCount,
                        focusInAlert: Boolean(active && alertEl.contains(active)),
                        hasBodyClass: document.body.classList.contains('has-player-alert'),
                        colors: {
                          alertBg: style.backgroundColor,
                          alertText: textStyle.color,
                          retryBg: retryStyle.backgroundColor,
                          retryText: retryStyle.color,
                          dismissBg: dismissStyle.backgroundColor,
                          dismissText: dismissStyle.color,
                        },
                      };
                    }"""
                )

                if s3["alertHidden"] or not s3["alertText"]:
                    failures.append(f"[S3] #player-alert should be visible on audio 404: {s3}")
                if s3["retryHidden"] or s3["dismissHidden"]:
                    failures.append(f"[S3] Retry and Dismiss buttons should be visible on audio 404: {s3}")
                if s3["badgeText"] != "Chunk 2 / 16":
                    failures.append(
                        f"[S3] #active-chunk-badge snapped back after audio 404: got {s3['badgeText']!r}, expected 'Chunk 2 / 16'"
                    )
                if s3["pendingSeekListeners"] != 0:
                    failures.append(
                        f"[S3] Orphaned loadedmetadata listener after audio 404: count={s3['pendingSeekListeners']}"
                    )
                if s3["focusInAlert"]:
                    failures.append(f"[S3] Focus moved into #player-alert on audio 404: {s3}")
                if not s3["hasBodyClass"]:
                    failures.append("[S3] body.has-player-alert class missing")

                # Check light theme WCAG AA contrast (>= 4.5:1)
                c_light = s3["colors"]
                for label, fg, bg in [
                    ("light alert text", c_light["alertText"], c_light["alertBg"]),
                    ("light retry btn", c_light["retryText"], c_light["retryBg"]),
                    ("light dismiss btn", c_light["dismissText"], c_light["dismissBg"]),
                ]:
                    ratio = contrast_ratio(fg, bg)
                    if ratio < 4.5:
                        failures.append(f"[Contrast] {label} ratio {ratio:.2f}:1 < 4.5:1 ({fg} on {bg})")

                if screenshot_dir:
                    page.screenshot(path=str(screenshot_dir / "audio-404-alert-light.png"))

                # Switch to dark theme and check dark contrast + screenshot
                page.click("#toggle-theme")  # light
                page.click("#toggle-theme")  # dark
                page.wait_for_timeout(250)
                c_dark = page.evaluate(
                    """() => {
                      const alertEl = document.getElementById('player-alert');
                      const alertText = document.getElementById('player-alert-text');
                      const retryBtn = document.getElementById('btn-alert-retry');
                      const dismissBtn = document.getElementById('btn-alert-dismiss');
                      return {
                        alertBg: getComputedStyle(alertEl).backgroundColor,
                        alertText: getComputedStyle(alertText).color,
                        retryBg: getComputedStyle(retryBtn).backgroundColor,
                        retryText: getComputedStyle(retryBtn).color,
                        dismissBg: getComputedStyle(dismissBtn).backgroundColor,
                        dismissText: getComputedStyle(dismissBtn).color,
                      };
                    }"""
                )
                for label, fg, bg in [
                    ("dark alert text", c_dark["alertText"], c_dark["alertBg"]),
                    ("dark retry btn", c_dark["retryText"], c_dark["retryBg"]),
                    ("dark dismiss btn", c_dark["dismissText"], c_dark["dismissBg"]),
                ]:
                    ratio = contrast_ratio(fg, bg)
                    if ratio < 4.5:
                        failures.append(f"[Contrast] {label} ratio {ratio:.2f}:1 < 4.5:1 ({fg} on {bg})")

                if screenshot_dir:
                    page.screenshot(path=str(screenshot_dir / "audio-404-alert-dark.png"))

                # Switch back to auto theme
                page.click("#toggle-theme")

                # Restore audio/part1.mp3 and click Retry
                fail_audio["active"] = False
                page.click("#btn-alert-retry")
                page.wait_for_function(
                    "() => { const a = document.getElementById('audio-el'); return !a.paused && a.currentTime >= 14.0; }",
                    timeout=8000,
                )
                page.wait_for_timeout(150)

                s4 = page.evaluate(
                    """() => {
                      const a = document.getElementById('audio-el');
                      return {
                        alertHidden: document.getElementById('player-alert').hidden,
                        paused: a.paused,
                        currentTime: a.currentTime,
                        badgeText: document.getElementById('active-chunk-badge').textContent,
                      };
                    }"""
                )
                if not s4["alertHidden"]:
                    failures.append(f"[S4] #player-alert should be hidden after audio Retry: {s4}")
                if s4["paused"] or s4["currentTime"] < 14.0:
                    failures.append(f"[S4] Audio should be playing at Chunk 2 timestamp (~15s): {s4}")

                page.evaluate("() => document.getElementById('audio-el').pause()")

                # --------------------------------------------------------------
                # Scenario 5: Pressing Q twice on Chunk 1 re-triggers #live-status
                # --------------------------------------------------------------
                page.locator(".chunk-pill").nth(0).click()
                page.wait_for_timeout(100)
                page.evaluate("() => { document.getElementById('audio-el').pause(); document.activeElement?.blur(); window.__liveStatusHistory = []; }")

                page.keyboard.press("q")
                page.wait_for_timeout(120)
                page.keyboard.press("q")
                page.wait_for_timeout(120)

                history = page.evaluate("() => window.__liveStatusHistory.map(x => x.text)")
                expected_msg = "No quote found in Chunk 1"
                # Each press should clear ("") then set expected_msg
                empty_count = sum(1 for t in history if t == "")
                msg_count = sum(1 for t in history if t == expected_msg)
                if msg_count < 2 or empty_count < 1:
                    failures.append(
                        f"[S5] Pressing Q twice did not clear and rewrite #live-status twice: history={history}"
                    )

                context.close()

                # --------------------------------------------------------------
                # Scenario 6: Rapid chunk switching during audio load -> no AbortError alert
                # --------------------------------------------------------------
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()
                page.add_init_script(LIVE_REGION_OBSERVER_SCRIPT)
                page.route("**://fonts.googleapis.com/**", lambda r: r.abort())
                page.route("**://fonts.gstatic.com/**", lambda r: r.abort())
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_selector(".chunk-pill", timeout=5000)
                page.evaluate("() => { document.getElementById('audio-el').muted = true; }")

                for idx in (1, 2, 3, 4, 2, 0):
                    page.locator(".chunk-pill").nth(idx).click()
                    page.wait_for_timeout(20)
                page.wait_for_timeout(400)

                s6 = page.evaluate(
                    """() => ({
                      alertHidden: document.getElementById('player-alert').hidden,
                      alertHistory: window.__playerAlertHistory,
                    })"""
                )
                if not s6["alertHidden"] or any(h["text"] for h in s6["alertHistory"]):
                    failures.append(f"[S6] Rapid chunk switching triggered false alert: {s6}")

                context.close()

                # --------------------------------------------------------------
                # Scenario 7: Narrow viewport (320px) reflow with alert + loop bar
                # --------------------------------------------------------------
                context = browser.new_context(
                    viewport={"width": 320, "height": 640},
                    has_touch=True,
                    is_mobile=True,
                )
                page = context.new_page()
                page.route("**://fonts.googleapis.com/**", lambda r: r.abort())
                page.route("**://fonts.gstatic.com/**", lambda r: r.abort())
                page.route(
                    "**/audio/part1.mp3",
                    lambda r: r.fulfill(status=404, content_type="text/plain", body="Not Found"),
                )
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_selector(".chunk-pill", timeout=5000)

                # Trigger both loop bar and audio 404 alert
                page.click("#toggle-loop")
                page.wait_for_function(
                    "() => !document.getElementById('player-alert').hidden",
                    timeout=5000,
                )
                page.wait_for_timeout(150)

                s7 = page.evaluate(
                    """() => {
                      const innerWidth = window.innerWidth;
                      const scrollWidth = document.documentElement.scrollWidth;
                      const dock = document.querySelector('.player-dock');
                      const dockRect = dock.getBoundingClientRect();
                      const bodyPadBottom = parseFloat(getComputedStyle(document.body).paddingBottom) || 0;
                      const retryRect = document.getElementById('btn-alert-retry').getBoundingClientRect();
                      const dismissRect = document.getElementById('btn-alert-dismiss').getBoundingClientRect();
                      return {
                        innerWidth,
                        scrollWidth,
                        dockHeight: dockRect.height,
                        bodyPadBottom,
                        retryRect: { left: retryRect.left, right: retryRect.right, height: retryRect.height },
                        dismissRect: { left: dismissRect.left, right: dismissRect.right, height: dismissRect.height },
                      };
                    }"""
                )

                if s7["scrollWidth"] > s7["innerWidth"] + 0.5:
                    failures.append(f"[S7] 320px horizontal overflow with alert+loop: {s7}")
                if s7["bodyPadBottom"] < s7["dockHeight"] - 1.0:
                    failures.append(f"[S7] 320px body padding-bottom < dockHeight: {s7}")
                for name in ("retryRect", "dismissRect"):
                    r = s7[name]
                    if r["left"] < -0.5 or r["right"] > s7["innerWidth"] + 0.5:
                        failures.append(f"[S7] 320px {name} clips outside viewport: {r}")
                    if r["height"] < 43.5:
                        failures.append(f"[S7] 320px coarse {name} height < 44px: {r}")

                if screenshot_dir:
                    page.screenshot(path=str(screenshot_dir / "audio-404-alert-320px.png"))

                context.close()
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    if failures:
        print(f"STATUS_ALERTS_FAILED ({len(failures)} issues):")
        for f in failures:
            print("  -", f)
        return 1

    print("ALL_STATUS_ALERTS_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verify WCAG 2.2 SC 4.1.3 status messages and dock alert banner.")
    parser.add_argument("--screenshot-dir", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(run_suite(screenshot_dir=args.screenshot_dir))


if __name__ == "__main__":
    main()
