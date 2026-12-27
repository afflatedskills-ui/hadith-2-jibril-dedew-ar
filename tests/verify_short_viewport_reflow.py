#!/usr/bin/env python3
"""
Playwright regression check for short-viewport chrome unpinning, narrow toolbar
wrapping, and auto-scroll clearance (WCAG 2.2 SC 1.4.10 Reflow & SC 1.4.4 Resize Text).

Usage:
  python3 tests/verify_short_viewport_reflow.py
  python3 tests/verify_short_viewport_reflow.py --screenshots-dir /tmp/reflow-screenshots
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
    """Static file handler supporting HTTP Range requests for audio seeking."""

    def log_message(self, format, *args):
        pass

    def send_head(self):
        path = self.translate_path(self.path)
        if os.path.isdir(path) or not os.path.exists(path):
            return super().send_head()

        range_header = self.headers.get("Range")
        if not range_header:
            return super().send_head()

        m = re.match(r"bytes=(\d*)-(\d*)", range_header)
        if not m:
            return super().send_head()

        file_size = os.path.getsize(path)
        start_str, end_str = m.groups()
        start = int(start_str) if start_str else 0
        end = int(end_str) if end_str else file_size - 1
        end = min(end, file_size - 1)
        if start > end or start >= file_size:
            self.send_error(416, "Requested Range Not Satisfiable")
            return None

        length = end - start + 1
        f = open(path, "rb")
        f.seek(start)
        self.send_response(206)
        self.send_header("Content-type", self.guess_type(path))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        self._range_remaining = length
        return f

    def copyfile(self, source, outputfile):
        remaining = getattr(self, "_range_remaining", None)
        try:
            if remaining is None:
                super().copyfile(source, outputfile)
                return
            bufsize = 64 * 1024
            while remaining > 0:
                chunk = source.read(min(bufsize, remaining))
                if not chunk:
                    break
                outputfile.write(chunk)
                remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self._range_remaining = None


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


def inspect_layout(page) -> dict:
    return page.evaluate(
        """() => {
          const doc = document.documentElement;
          const body = document.body;
          const sticky = document.getElementById('sticky-controls');
          const toolbar = document.querySelector('.controls-toolbar');
          const chunkStrip = document.getElementById('chunk-nav');
          const dock = document.querySelector('.player-dock');
          const chips = Array.from(toolbar.querySelectorAll('.chip'));

          const docStyle = getComputedStyle(doc);
          const bodyStyle = getComputedStyle(body);
          const stickyStyle = getComputedStyle(sticky);
          const toolbarStyle = getComputedStyle(toolbar);
          const chunkStyle = getComputedStyle(chunkStrip);
          const dockStyle = getComputedStyle(dock);

          const toolbarRect = toolbar.getBoundingClientRect();
          const chipRects = chips.map((c) => {
            const r = c.getBoundingClientRect();
            return {
              id: c.id,
              left: r.left,
              right: r.right,
              top: r.top,
              bottom: r.bottom,
              width: r.width,
              height: r.height,
            };
          });

          const hiddenChips = chipRects.filter(
            (r) => r.left < -0.5 || r.right > window.innerWidth + 0.5 || r.width <= 0 || r.height <= 0
          );

          return {
            innerWidth: window.innerWidth,
            innerHeight: window.innerHeight,
            docScrollWidth: doc.scrollWidth,
            docClientWidth: doc.clientWidth,
            scrollPaddingTop: parseFloat(docStyle.scrollPaddingTop) || 0,
            scrollPaddingBottom: parseFloat(docStyle.scrollPaddingBottom) || 0,
            bodyPaddingBottom: parseFloat(bodyStyle.paddingBottom) || 0,
            stickyPosition: stickyStyle.position,
            stickyBoxShadow: stickyStyle.boxShadow,
            dockPosition: dockStyle.position,
            dockBoxShadow: dockStyle.boxShadow,
            toolbarFlexWrap: toolbarStyle.flexWrap,
            toolbarScrollWidth: toolbar.scrollWidth,
            toolbarClientWidth: toolbar.clientWidth,
            toolbarWidth: toolbarRect.width,
            chipCount: chips.length,
            hiddenChipIds: hiddenChips.map((c) => c.id),
            minChipHeight: Math.min(...chipRects.map((c) => c.height)),
            chunkStripFlexWrap: chunkStyle.flexWrap,
            chunkStripOverflowX: chunkStyle.overflowX,
            chunkStripScrollWidth: chunkStrip.scrollWidth,
            chunkStripClientWidth: chunkStrip.clientWidth,
          };
        }"""
    )


def toggle_loop_bar(page, visible: bool):
    page.evaluate(
        """(show) => {
          const bar = document.getElementById('loop-bar');
          const clearBtn = document.getElementById('btn-loop-clear');
          if (show) {
            const audio = document.getElementById('audio-el');
            audio.muted = true;
            if (bar.hidden) {
              document.getElementById('toggle-loop').click();
              audio.pause();
            }
          } else if (bar && !bar.hidden && clearBtn) {
            clearBtn.click();
          }
        }""",
        visible,
    )
    page.wait_for_timeout(100)


def open_page(browser, url: str, width: int, height: int, font_size: int | None = None, coarse: bool = False):
    context = browser.new_context(
        viewport={"width": width, "height": height},
        has_touch=coarse,
        is_mobile=coarse,
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
    if font_size is not None:
        cdp = context.new_cdp_session(page)
        cdp.send("Page.setFontSizes", {"fontSizes": {"standard": font_size}})
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector(".segment-card")
    page.wait_for_selector(".chunk-pill")
    page.wait_for_timeout(120)
    return context, page


def run_checks(screenshots_dir: Path | None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    failures = []
    results = []

    if screenshots_dir:
        screenshots_dir.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
            )
            try:
                # 1. 320x256 (400% zoom) — default and loop-active
                ctx, page = open_page(browser, url, 320, 256)
                for loop_on in (False, True):
                    label = f"320x256/{'loop-on' if loop_on else 'loop-off'}"
                    toggle_loop_bar(page, loop_on)
                    m = inspect_layout(page)
                    results.append({"case": label, **m})

                    if m["stickyPosition"] != "static":
                        failures.append(f"[{label}] expected .sticky-controls position: static, got {m['stickyPosition']}")
                    if m["dockPosition"] != "static":
                        failures.append(f"[{label}] expected .player-dock position: static, got {m['dockPosition']}")
                    if m["stickyBoxShadow"] != "none":
                        failures.append(f"[{label}] expected .sticky-controls box-shadow: none, got {m['stickyBoxShadow']}")
                    if m["dockBoxShadow"] != "none":
                        failures.append(f"[{label}] expected .player-dock box-shadow: none, got {m['dockBoxShadow']}")
                    if m["bodyPaddingBottom"] != 0:
                        failures.append(f"[{label}] expected body padding-bottom: 0, got {m['bodyPaddingBottom']}")
                    if m["scrollPaddingTop"] != 0 or m["scrollPaddingBottom"] != 0:
                        failures.append(
                            f"[{label}] expected html scroll-padding top/bottom 0, got {m['scrollPaddingTop']}/{m['scrollPaddingBottom']}"
                        )
                    if m["toolbarFlexWrap"] != "wrap":
                        failures.append(f"[{label}] expected .controls-toolbar flex-wrap: wrap, got {m['toolbarFlexWrap']}")
                    if m["toolbarScrollWidth"] > m["toolbarClientWidth"] + 0.5:
                        failures.append(
                            f"[{label}] .controls-toolbar overflow: scrollWidth={m['toolbarScrollWidth']} > clientWidth={m['toolbarClientWidth']}"
                        )
                    if m["chipCount"] != 9 or m["hiddenChipIds"]:
                        failures.append(f"[{label}] expected all 9 chips visible, count={m['chipCount']} hidden={m['hiddenChipIds']}")
                    if m["chunkStripFlexWrap"] != "wrap":
                        failures.append(f"[{label}] expected .chunk-strip flex-wrap: wrap, got {m['chunkStripFlexWrap']}")
                    if m["chunkStripScrollWidth"] > m["chunkStripClientWidth"] + 0.5:
                        failures.append(
                            f"[{label}] .chunk-strip overflow: scrollWidth={m['chunkStripScrollWidth']} > clientWidth={m['chunkStripClientWidth']}"
                        )
                    if m["docScrollWidth"] > m["innerWidth"] + 0.5:
                        failures.append(f"[{label}] document horizontal overflow: {m['docScrollWidth']} > {m['innerWidth']}")

                    if screenshots_dir and not loop_on:
                        page.screenshot(path=str(screenshots_dir / "reflow-320x256-top.png"))

                # Test active playback auto-scroll at 320x256
                toggle_loop_bar(page, False)
                page.evaluate("() => { document.getElementById('audio-el').muted = true; }")
                # Start playback on chunk 3, then scroll away to top so the next word transition
                # triggers updateSpokenStyling() during active playback
                target_word = page.locator("#chunk-2 .word").first
                target_word.click()
                page.wait_for_function(
                    "() => { const a = document.getElementById('audio-el'); return !a.paused && a.readyState >= 2; }",
                    timeout=5000,
                )
                initial_widx = page.evaluate(
                    "() => document.querySelector('.word.is-active')?.dataset.widx || null"
                )
                page.evaluate("() => window.scrollTo(0, 0)")
                # Wait for playback to advance to a subsequent word so updateSpokenStyling runs
                page.wait_for_function(
                    """(prevIdx) => {
                      const active = document.querySelector('.word.is-active');
                      return active && active.dataset.widx !== prevIdx;
                    }""",
                    arg=initial_widx,
                    timeout=5000,
                )
                # Wait for smooth scrollIntoView to bring the active word into the viewport
                page.wait_for_function(
                    """() => {
                      const active = document.querySelector('.word.is-active');
                      if (!active) return false;
                      const r = active.getBoundingClientRect();
                      return r.top >= 0 && r.bottom <= window.innerHeight;
                    }""",
                    timeout=5000,
                )
                page.wait_for_timeout(100)
                scroll_check = page.evaluate(
                    """() => {
                      const audio = document.getElementById('audio-el');
                      const active = document.querySelector('.word.is-active');
                      if (!active) return { hasActive: false };
                      const r = active.getBoundingClientRect();
                      const paused = audio.paused;
                      audio.pause();
                      return {
                        hasActive: true,
                        paused,
                        widx: active.dataset.widx,
                        top: r.top,
                        bottom: r.bottom,
                        vh: window.innerHeight,
                        scrollY: window.scrollY,
                      };
                    }"""
                )
                results.append({"case": "320x256/autoscroll", **scroll_check})
                if not scroll_check.get("hasActive"):
                    failures.append("[320x256/autoscroll] no active word highlighted")
                else:
                    if scroll_check["top"] < -1 or scroll_check["bottom"] > scroll_check["vh"] + 1:
                        failures.append(
                            f"[320x256/autoscroll] active word outside viewport: top={scroll_check['top']:.1f}, bottom={scroll_check['bottom']:.1f}, vh={scroll_check['vh']}"
                        )
                if screenshots_dir:
                    page.screenshot(path=str(screenshots_dir / "reflow-320x256-reading.png"))
                ctx.close()

                # 2. 1280x800 with 32px root font size (200% text resize -> 25em <= 34em)
                ctx, page = open_page(browser, url, 1280, 800, font_size=32)
                m = inspect_layout(page)
                results.append({"case": "1280x800/32px-font", **m})
                if m["stickyPosition"] != "static":
                    failures.append(f"[1280x800/32px-font] expected .sticky-controls position: static, got {m['stickyPosition']}")
                if m["dockPosition"] != "static":
                    failures.append(f"[1280x800/32px-font] expected .player-dock position: static, got {m['dockPosition']}")
                if m["docScrollWidth"] > m["innerWidth"] + 0.5:
                    failures.append(f"[1280x800/32px-font] document overflow: {m['docScrollWidth']} > {m['innerWidth']}")
                if screenshots_dir:
                    page.screenshot(path=str(screenshots_dir / "reflow-1280x800-text200.png"))
                ctx.close()

                # 3. 1280x800 with default 16px root font size (50em > 34em)
                ctx, page = open_page(browser, url, 1280, 800)
                m = inspect_layout(page)
                results.append({"case": "1280x800/16px-font", **m})
                if m["stickyPosition"] != "sticky":
                    failures.append(f"[1280x800/16px-font] expected .sticky-controls position: sticky, got {m['stickyPosition']}")
                if m["dockPosition"] != "fixed":
                    failures.append(f"[1280x800/16px-font] expected .player-dock position: fixed, got {m['dockPosition']}")
                if m["docScrollWidth"] > m["innerWidth"] + 0.5:
                    failures.append(f"[1280x800/16px-font] document overflow: {m['docScrollWidth']} > {m['innerWidth']}")
                ctx.close()

                # 4. 375x667 portrait mobile (41.7em > 34em)
                ctx, page = open_page(browser, url, 375, 667)
                m = inspect_layout(page)
                results.append({"case": "375x667/16px-font", **m})
                if m["dockPosition"] != "fixed":
                    failures.append(f"[375x667/16px-font] expected .player-dock position: fixed, got {m['dockPosition']}")
                if m["toolbarFlexWrap"] != "wrap":
                    failures.append(f"[375x667/16px-font] expected .controls-toolbar flex-wrap: wrap, got {m['toolbarFlexWrap']}")
                if m["toolbarScrollWidth"] > m["toolbarClientWidth"] + 0.5:
                    failures.append(
                        f"[375x667/16px-font] .controls-toolbar overflow: {m['toolbarScrollWidth']} > {m['toolbarClientWidth']}"
                    )
                if m["chipCount"] != 9 or m["hiddenChipIds"]:
                    failures.append(f"[375x667/16px-font] expected all 9 chips visible, hidden={m['hiddenChipIds']}")
                if m["chunkStripOverflowX"] != "auto":
                    failures.append(f"[375x667/16px-font] expected .chunk-strip overflow-x: auto, got {m['chunkStripOverflowX']}")
                if m["docScrollWidth"] > m["innerWidth"] + 0.5:
                    failures.append(f"[375x667/16px-font] document overflow: {m['docScrollWidth']} > {m['innerWidth']}")
                if screenshots_dir:
                    page.screenshot(path=str(screenshots_dir / "reflow-375x667-mobile.png"))
                ctx.close()

                # 5. 390x844 portrait mobile (coarse touch pointer) for visual comparison with Stitch design
                ctx, page = open_page(browser, url, 390, 844, coarse=True)
                m = inspect_layout(page)
                results.append({"case": "390x844/coarse", **m})
                if m["minChipHeight"] < 43.5:
                    failures.append(f"[390x844/coarse] expected chip min height >= 44px, got {m['minChipHeight']:.1f}px")
                if m["toolbarScrollWidth"] > m["toolbarClientWidth"] + 0.5:
                    failures.append(
                        f"[390x844/coarse] .controls-toolbar overflow: {m['toolbarScrollWidth']} > {m['toolbarClientWidth']}"
                    )
                if screenshots_dir:
                    page.screenshot(path=str(screenshots_dir / "reflow-390x844-mobile.png"))
                ctx.close()
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("SHORT_VIEWPORT_REFLOW_RESULTS=" + json.dumps(results, indent=2))
    if failures:
        print(f"FAILED ({len(failures)} issues):")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("ALL_SHORT_VIEWPORT_REFLOW_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verify short-viewport chrome unpinning and toolbar wrapping.")
    parser.add_argument("--screenshots-dir", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(run_checks(args.screenshots_dir))


if __name__ == "__main__":
    main()
