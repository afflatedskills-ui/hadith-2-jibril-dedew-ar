#!/usr/bin/env python3
"""
Playwright regression check for shared chunk playback sync helper:
- WCAG 2.2 SC 4.1.2 Name, Role, Value (aria-pressed + dynamic aria-label on all 16 .segment-play-btn)
- WCAG 2.2 SC 2.5.3 Label in Name (visible seg.ts timestamp preserved in both play and pause aria-label)
- WCAG 2.2 SC 1.1.1 Non-text Content (decorative play/pause SVGs keep aria-hidden="true" and swap via CSS/hidden)
- Synchronization across chunk clicks, #btn-play-pause, Space/k shortcuts, chunk changes, and word-range/quote loops
- Visual distinction and >= 4.5:1 contrast for active paused vs active playing in light & dark themes
- Zero button/header layout shift at 320px and 1280px viewports

Usage:
  python3 tests/verify_chunk_playback_sync.py
  python3 tests/verify_chunk_playback_sync.py --screenshots-dir /tmp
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


def parse_rgb(color_str: str) -> tuple[int, int, int, float]:
    m = re.match(
        r"rgba?\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)(?:\s*,\s*(\d+(?:\.\d+)?))?\s*\)",
        color_str.strip(),
    )
    if not m:
        raise ValueError(f"Unsupported color string: {color_str!r}")
    return (
        int(round(float(m.group(1)))),
        int(round(float(m.group(2)))),
        int(round(float(m.group(3)))),
        float(m.group(4)) if m.group(4) is not None else 1.0,
    )


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(c1_str: str, c2_str: str) -> float:
    l1 = relative_luminance(parse_rgb(c1_str)[:3])
    l2 = relative_luminance(parse_rgb(c2_str)[:3])
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def read_all_chunk_buttons(page) -> list[dict]:
    return page.evaluate(
        """() => {
          return Array.from(document.querySelectorAll('.segment-play-btn')).map((btn, idx) => {
            const playIcon = btn.querySelector('.segment-play-icon');
            const pauseIcon = btn.querySelector('.segment-pause-icon');
            const tsSpan = btn.querySelector('span');
            const style = getComputedStyle(btn);
            const playDisplay = playIcon ? getComputedStyle(playIcon).display : null;
            const pauseDisplay = pauseIcon ? getComputedStyle(pauseIcon).display : null;
            const rect = btn.getBoundingClientRect();
            return {
              idx,
              ts: tsSpan ? tsSpan.textContent.trim() : '',
              ariaPressed: btn.getAttribute('aria-pressed'),
              ariaLabel: btn.getAttribute('aria-label'),
              playIconHiddenAttr: playIcon ? playIcon.hasAttribute('hidden') : null,
              pauseIconHiddenAttr: pauseIcon ? pauseIcon.hasAttribute('hidden') : null,
              playIconAriaHidden: playIcon ? playIcon.getAttribute('aria-hidden') : null,
              pauseIconAriaHidden: pauseIcon ? pauseIcon.getAttribute('aria-hidden') : null,
              playDisplay,
              pauseDisplay,
              bg: style.backgroundColor,
              fg: style.color,
              boxShadow: style.boxShadow,
              width: rect.width,
              height: rect.height,
            };
          });
        }"""
    )


def assert_chunk_states(buttons: list[dict], playing_idx: int | None, context: str, failures: list[str]):
    if len(buttons) != 16:
        failures.append(f"[{context}] Expected 16 .segment-play-btn elements, got {len(buttons)}")
        return

    for b in buttons:
        idx = b["idx"]
        n = idx + 1
        ts = b["ts"]
        is_playing = playing_idx == idx
        expected_pressed = "true" if is_playing else "false"
        expected_label = f"Pause chunk {n} at {ts}" if is_playing else f"Play chunk {n} starting at {ts}"

        if b["ariaPressed"] != expected_pressed:
            failures.append(f"[{context}] chunk {n} aria-pressed={b['ariaPressed']!r}, expected {expected_pressed!r}")
        if b["ariaLabel"] != expected_label:
            failures.append(f"[{context}] chunk {n} aria-label={b['ariaLabel']!r}, expected {expected_label!r}")
        if ts not in (b["ariaLabel"] or ""):
            failures.append(f"[{context}] chunk {n} SC 2.5.3 violation: visible {ts!r} not in aria-label {b['ariaLabel']!r}")
        if b["playIconAriaHidden"] != "true" or b["pauseIconAriaHidden"] != "true":
            failures.append(f"[{context}] chunk {n} SVG icons missing aria-hidden='true'")

        if is_playing:
            if b["playDisplay"] != "none" or not b["playIconHiddenAttr"]:
                failures.append(f"[{context}] chunk {n} play SVG should be hidden while playing: {b}")
            if b["pauseDisplay"] == "none" or b["pauseIconHiddenAttr"]:
                failures.append(f"[{context}] chunk {n} pause SVG should be visible while playing: {b}")
        else:
            if b["playDisplay"] == "none" or b["playIconHiddenAttr"]:
                failures.append(f"[{context}] chunk {n} play SVG should be visible while paused: {b}")
            if b["pauseDisplay"] != "none" or not b["pauseIconHiddenAttr"]:
                failures.append(f"[{context}] chunk {n} pause SVG should be hidden while paused: {b}")


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    failures: list[str] = []
    summary: dict = {}

    if screenshots_dir is not None:
        screenshots_dir.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
            )
            context = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
            page = context.new_page()
            page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
            page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
            page.goto(url, wait_until="networkidle")
            page.wait_for_selector(".segment-play-btn")

            # Prepare muted audio metadata
            page.evaluate(
                """() => {
                  const a = document.getElementById('audio-el');
                  a.muted = true;
                  if (a.readyState < 1) {
                    a.preload = 'metadata';
                    a.load();
                  }
                }"""
            )
            page.wait_for_function(
                "() => { const a = document.getElementById('audio-el'); return a && a.readyState >= 1 && Number.isFinite(a.duration) && a.duration > 0; }",
                timeout=15000,
            )

            # 1. Initial paused load
            initial_btns = read_all_chunk_buttons(page)
            assert_chunk_states(initial_btns, None, "initial load", failures)
            paused_btn0 = initial_btns[0]

            if screenshots_dir is not None:
                page.evaluate("() => window.scrollTo(0, 0)")
                page.wait_for_timeout(120)
                page.screenshot(path=str(screenshots_dir / "chunk_sync_light_paused.png"), full_page=False)

            # 2. Click chunk 1 play button -> playing state
            page.locator(".segment-play-btn").nth(0).click()
            page.wait_for_function(
                "() => !document.getElementById('audio-el').paused && document.querySelectorAll('.segment-play-btn')[0].getAttribute('aria-pressed') === 'true'",
                timeout=5000,
            )
            playing_btns = read_all_chunk_buttons(page)
            assert_chunk_states(playing_btns, 0, "playing chunk 1 via chunk button", failures)
            playing_btn0 = playing_btns[0]

            # Check distinct styling and zero layout shift between active paused and active playing
            if playing_btn0["bg"] == paused_btn0["bg"]:
                failures.append(f"[light] Active playing bg {playing_btn0['bg']} == active paused bg {paused_btn0['bg']}")
            if abs(playing_btn0["width"] - paused_btn0["width"]) > 0.5 or abs(playing_btn0["height"] - paused_btn0["height"]) > 0.5:
                failures.append(
                    f"[1280x800] Chunk 1 button size shifted on play: paused=({paused_btn0['width']:.2f}x{paused_btn0['height']:.2f}) vs playing=({playing_btn0['width']:.2f}x{playing_btn0['height']:.2f})"
                )

            light_paused_contrast = contrast_ratio(paused_btn0["fg"], paused_btn0["bg"])
            light_playing_contrast = contrast_ratio(playing_btn0["fg"], playing_btn0["bg"])
            if light_paused_contrast < 4.5:
                failures.append(f"[light] Active paused button contrast {light_paused_contrast:.2f}:1 < 4.5:1")
            if light_playing_contrast < 4.5:
                failures.append(f"[light] Active playing button contrast {light_playing_contrast:.2f}:1 < 4.5:1")

            if screenshots_dir is not None:
                page.evaluate("() => window.scrollTo(0, 0)")
                page.wait_for_timeout(120)
                page.screenshot(path=str(screenshots_dir / "chunk_sync_light_playing.png"), full_page=False)

            # Check dark theme contrast & distinct styling while playing
            page.evaluate("() => document.documentElement.setAttribute('data-theme', 'dark')")
            page.wait_for_timeout(120)
            dark_playing_btn0 = read_all_chunk_buttons(page)[0]
            if screenshots_dir is not None:
                page.evaluate("() => window.scrollTo(0, 0)")
                page.wait_for_timeout(120)
                page.screenshot(path=str(screenshots_dir / "chunk_sync_dark_playing.png"), full_page=False)

            # 3. Pause via chunk button click
            page.locator(".segment-play-btn").nth(0).click()
            page.wait_for_function(
                "() => document.getElementById('audio-el').paused && document.querySelectorAll('.segment-play-btn')[0].getAttribute('aria-pressed') === 'false'",
                timeout=5000,
            )
            dark_paused_btns = read_all_chunk_buttons(page)
            assert_chunk_states(dark_paused_btns, None, "paused via chunk button", failures)
            dark_paused_btn0 = dark_paused_btns[0]

            if dark_playing_btn0["bg"] == dark_paused_btn0["bg"]:
                failures.append(f"[dark] Active playing bg {dark_playing_btn0['bg']} == active paused bg {dark_paused_btn0['bg']}")
            dark_paused_contrast = contrast_ratio(dark_paused_btn0["fg"], dark_paused_btn0["bg"])
            dark_playing_contrast = contrast_ratio(dark_playing_btn0["fg"], dark_playing_btn0["bg"])
            if dark_paused_contrast < 4.5:
                failures.append(f"[dark] Active paused button contrast {dark_paused_contrast:.2f}:1 < 4.5:1")
            if dark_playing_contrast < 4.5:
                failures.append(f"[dark] Active playing button contrast {dark_playing_contrast:.2f}:1 < 4.5:1")

            page.evaluate("() => document.documentElement.setAttribute('data-theme', 'light')")

            # 4. Play via #btn-play-pause, pause via #btn-play-pause
            page.click("#btn-play-pause")
            page.wait_for_function(
                "() => !document.getElementById('audio-el').paused && document.querySelectorAll('.segment-play-btn')[0].getAttribute('aria-pressed') === 'true'",
                timeout=5000,
            )
            assert_chunk_states(read_all_chunk_buttons(page), 0, "playing via #btn-play-pause", failures)

            page.click("#btn-play-pause")
            page.wait_for_function(
                "() => document.getElementById('audio-el').paused && document.querySelectorAll('.segment-play-btn')[0].getAttribute('aria-pressed') === 'false'",
                timeout=5000,
            )
            assert_chunk_states(read_all_chunk_buttons(page), None, "paused via #btn-play-pause", failures)

            # 5. Play & pause via Space and k shortcuts
            page.evaluate("() => document.activeElement && document.activeElement.blur()")
            page.keyboard.press("Space")
            page.wait_for_function(
                "() => !document.getElementById('audio-el').paused && document.querySelectorAll('.segment-play-btn')[0].getAttribute('aria-pressed') === 'true'",
                timeout=5000,
            )
            assert_chunk_states(read_all_chunk_buttons(page), 0, "playing via Space", failures)

            page.keyboard.press("k")
            page.wait_for_function(
                "() => document.getElementById('audio-el').paused && document.querySelectorAll('.segment-play-btn')[0].getAttribute('aria-pressed') === 'false'",
                timeout=5000,
            )
            assert_chunk_states(read_all_chunk_buttons(page), None, "paused via k", failures)

            # 6. Switch to chunk 2 while playing
            page.locator(".segment-play-btn").nth(1).click()
            page.wait_for_function(
                "() => !document.getElementById('audio-el').paused && document.querySelectorAll('.segment-play-btn')[1].getAttribute('aria-pressed') === 'true'",
                timeout=5000,
            )
            assert_chunk_states(read_all_chunk_buttons(page), 1, "playing chunk 2", failures)

            # 7. Activate quote/word-range loop -> all 16 chunk buttons reset to unpressed/play
            quote_btn_idx = page.evaluate(
                """() => {
                  const cards = Array.from(document.querySelectorAll('.segment-card'));
                  for (let i = 0; i < cards.length; i++) {
                    const q = cards[i].querySelector('.segment-loop-btn[aria-label*="quote"]');
                    if (q) return i;
                  }
                  return -1;
                }"""
            )
            if quote_btn_idx == -1:
                failures.append("Could not find a chunk with a quote loop button")
            else:
                page.locator(f"#chunk-{quote_btn_idx} .segment-loop-btn[aria-label*='quote']").click()
                page.wait_for_function(
                    "() => !document.getElementById('loop-bar').hidden && !document.getElementById('audio-el').paused",
                    timeout=5000,
                )
                assert_chunk_states(read_all_chunk_buttons(page), None, "quote range loop active", failures)

                # Clicking that chunk's play button clears range loop and switches button to playing
                page.locator(".segment-play-btn").nth(quote_btn_idx).click()
                page.wait_for_function(
                    f"() => document.getElementById('loop-bar').hidden && document.querySelectorAll('.segment-play-btn')[{quote_btn_idx}].getAttribute('aria-pressed') === 'true'",
                    timeout=5000,
                )
                assert_chunk_states(read_all_chunk_buttons(page), quote_btn_idx, "after exiting quote loop via chunk button", failures)

            # Pause audio before narrow viewport check
            page.evaluate("() => document.getElementById('audio-el').pause()")
            context.close()

            # 8. Narrow 320px viewport layout shift check
            narrow_ctx = browser.new_context(viewport={"width": 320, "height": 640}, reduced_motion="reduce")
            narrow_page = narrow_ctx.new_page()
            narrow_page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
            narrow_page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
            narrow_page.goto(url, wait_until="networkidle")
            narrow_page.wait_for_selector(".segment-play-btn")
            narrow_shift = narrow_page.evaluate(
                """() => {
                  const btn = document.querySelector('.segment-play-btn');
                  const header = btn.closest('.segment-header');
                  btn.style.transition = 'none';
                  btn.setAttribute('aria-pressed', 'false');
                  void btn.offsetWidth;
                  const beforeBtn = btn.getBoundingClientRect();
                  const beforeHeader = header.getBoundingClientRect();
                  btn.setAttribute('aria-pressed', 'true');
                  void btn.offsetWidth;
                  const afterBtn = btn.getBoundingClientRect();
                  const afterHeader = header.getBoundingClientRect();
                  return {
                    btnWidthDelta: Math.abs(afterBtn.width - beforeBtn.width),
                    btnHeightDelta: Math.abs(afterBtn.height - beforeBtn.height),
                    headerHeightDelta: Math.abs(afterHeader.height - beforeHeader.height),
                    btnHeight: afterBtn.height,
                  };
                }"""
            )
            if (
                narrow_shift["btnWidthDelta"] > 0.5
                or narrow_shift["btnHeightDelta"] > 0.5
                or narrow_shift["headerHeightDelta"] > 0.5
            ):
                failures.append(f"[320x640] Layout shift detected on .segment-play-btn toggle: {narrow_shift}")
            if narrow_shift["btnHeight"] < 32:
                failures.append(f"[320x640] .segment-play-btn height {narrow_shift['btnHeight']}px < 32px")
            narrow_ctx.close()

            browser.close()

            summary = {
                "lightContrast": {
                    "activePaused": round(light_paused_contrast, 2),
                    "activePlaying": round(light_playing_contrast, 2),
                },
                "darkContrast": {
                    "activePaused": round(dark_paused_contrast, 2),
                    "activePlaying": round(dark_playing_contrast, 2),
                },
                "narrow320Shift": narrow_shift,
            }
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("CHUNK_PLAYBACK_SYNC_SUMMARY=" + json.dumps(summary, indent=2))
    if failures:
        print("CHUNK_PLAYBACK_SYNC_FAILURES:")
        for f in failures:
            print("  -", f)
        return 1

    print("ALL_CHUNK_PLAYBACK_SYNC_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots-dir", type=str, default=None)
    args = parser.parse_args()
    screenshots_dir = Path(args.screenshots_dir) if args.screenshots_dir else None
    sys.exit(run_suite(screenshots_dir=screenshots_dir))


if __name__ == "__main__":
    main()
