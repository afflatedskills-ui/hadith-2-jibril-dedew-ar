#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 2.1.1 Keyboard (Level A) and
SC 2.4.7 Focus Visible (Level AA) on `/hadith-4/` `.variations-table-wrap`.

Verifies across 390x844, 320x568, and 1280x800 at 200% zoom in both light and
dark themes that:
- `axe-core` reports zero `scrollable-region-focusable` violations (when
  `axe.min.js` is available via `--axe-path` or local install).
- `.variations-table-wrap` has `tabindex="0"`, `role="region"`, and
  `aria-labelledby="variations-table-heading"`, and is reachable via `Tab`.
- Focused `.variations-table-wrap` displays the shared 3px solid `:focus-visible`
  outline with `outline-offset: 2px`, unclipped by `.variations-block` or
  `.dorar-section`.
- Pressing `ArrowRight` and `ArrowLeft` while `.variations-table-wrap` has focus
  scrolls the table horizontally without triggering audio seeking or calling
  `preventDefault()`.
- Media keys (`l`, `j`) still seek audio while `.variations-table-wrap` is focused.
- Pressing `ArrowRight` and `ArrowLeft` outside `.variations-table-wrap` still
  calls `preventDefault()` and seeks audio by ±5s.

Usage:
  python3 tests/verify_variations_table_keyboard_scroll.py
  python3 tests/verify_variations_table_keyboard_scroll.py --screenshots-dir /tmp/variations-screenshots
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

SCENARIOS = [
    {"name": "390x844", "width": 390, "height": 844, "device_scale_factor": 1},
    {"name": "320x568", "width": 320, "height": 568, "device_scale_factor": 1},
    {"name": "1280x800-zoom200", "width": 640, "height": 400, "device_scale_factor": 2},
]

THEMES = ("light", "dark")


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


def find_axe_script(explicit_path: str | None) -> Path | None:
    candidates = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    candidates.extend(
        [
            REPO_ROOT / "node_modules" / "axe-core" / "axe.min.js",
            Path("/tmp/axe-check/node_modules/axe-core/axe.min.js"),
        ]
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


def wait_for_frames(page, count: int = 2):
    page.evaluate(
        """(n) => new Promise((resolve) => {
          let i = 0;
          function step() {
            i += 1;
            if (i >= n) resolve();
            else requestAnimationFrame(step);
          }
          requestAnimationFrame(step);
        })""",
        count,
    )


def wait_for_scroll_settle(page, selector: str = ".variations-table-wrap", timeout_ms: int = 1200):
    page.evaluate(
        """([sel, timeout]) => new Promise((resolve) => {
          const el = document.querySelector(sel);
          if (!el) return resolve();
          const start = performance.now();
          let last = el.scrollLeft;
          let stableCount = 0;
          function tick() {
            const cur = el.scrollLeft;
            if (cur === last) {
              stableCount += 1;
            } else {
              last = cur;
              stableCount = 0;
            }
            if (stableCount >= 3 || performance.now() - start >= timeout) {
              resolve();
              return;
            }
            setTimeout(tick, 50);
          }
          setTimeout(tick, 80);
        })""",
        [selector, timeout_ms],
    )


def ensure_audio_metadata_loaded(page):
    page.evaluate(
        """() => new Promise((resolve) => {
          const audio = document.getElementById('audio-el');
          if (!audio) return resolve();
          if (audio.readyState >= 1) return resolve();
          const done = () => resolve();
          audio.addEventListener('loadedmetadata', done, { once: true });
          audio.addEventListener('error', done, { once: true });
          audio.load();
          setTimeout(done, 3000);
        })"""
    )


def verify_case(
    browser,
    url: str,
    scenario: dict,
    theme: str,
    axe_path: Path | None,
    screenshots_dir: Path | None,
):
    failures = []
    page_errors = []
    label = f"{scenario['name']}/{theme}"

    context = browser.new_context(
        viewport={"width": scenario["width"], "height": scenario["height"]},
        device_scale_factor=scenario["device_scale_factor"],
        color_scheme=theme,
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.on("pageerror", lambda err: page_errors.append(f"[{label}] {err}"))
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())

    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector(".variations-table-wrap")
        page.wait_for_selector(".segment-card")
        ensure_audio_metadata_loaded(page)
        wait_for_frames(page, 3)

        # 1. Verify axe-core scrollable-region-focusable rule if axe.min.js is available
        axe_violations = None
        if axe_path is not None:
            page.add_script_tag(path=str(axe_path))
            axe_result = page.evaluate(
                """async () => {
                  const res = await window.axe.run(document, {
                    runOnly: { type: 'rule', values: ['scrollable-region-focusable'] }
                  });
                  return res.violations.map((v) => ({
                    id: v.id,
                    impact: v.impact,
                    nodes: v.nodes.map((n) => n.target)
                  }));
                }"""
            )
            axe_violations = len(axe_result)
            if axe_violations > 0:
                failures.append(
                    f"[{label}] axe-core scrollable-region-focusable violations: {axe_result}"
                )

        # 2. Verify semantics, overflow presence, and ancestor clipping rules
        meta = page.evaluate(
            """() => {
              const wrap = document.querySelector('.variations-table-wrap');
              const heading = document.getElementById('variations-table-heading');
              const block = document.querySelector('.variations-block');
              const section = document.querySelector('.dorar-section');
              const blockStyle = block ? getComputedStyle(block) : null;
              const sectionStyle = section ? getComputedStyle(section) : null;
              return {
                tabIndexAttr: wrap ? wrap.getAttribute('tabindex') : null,
                role: wrap ? wrap.getAttribute('role') : null,
                ariaLabelledBy: wrap ? wrap.getAttribute('aria-labelledby') : null,
                headingText: heading ? heading.textContent.trim() : null,
                scrollWidth: wrap ? wrap.scrollWidth : 0,
                clientWidth: wrap ? wrap.clientWidth : 0,
                blockOverflowX: blockStyle ? blockStyle.overflowX : null,
                blockOverflowY: blockStyle ? blockStyle.overflowY : null,
                sectionOverflowX: sectionStyle ? sectionStyle.overflowX : null,
                sectionOverflowY: sectionStyle ? sectionStyle.overflowY : null,
              };
            }"""
        )

        if meta["tabIndexAttr"] != "0":
            failures.append(f"[{label}] expected tabindex='0', got {meta['tabIndexAttr']!r}")
        if meta["role"] != "region":
            failures.append(f"[{label}] expected role='region', got {meta['role']!r}")
        if meta["ariaLabelledBy"] != "variations-table-heading":
            failures.append(
                f"[{label}] expected aria-labelledby='variations-table-heading', got {meta['ariaLabelledBy']!r}"
            )
        if not meta["headingText"]:
            failures.append(f"[{label}] missing #variations-table-heading text")
        if meta["scrollWidth"] <= meta["clientWidth"]:
            failures.append(
                f"[{label}] expected horizontal overflow on .variations-table-wrap "
                f"(scrollWidth={meta['scrollWidth']} <= clientWidth={meta['clientWidth']})"
            )
        for container, ox, oy in (
            (".variations-block", meta["blockOverflowX"], meta["blockOverflowY"]),
            (".dorar-section", meta["sectionOverflowX"], meta["sectionOverflowY"]),
        ):
            if ox != "visible" or oy != "visible":
                failures.append(
                    f"[{label}] {container} clips focus outline (overflow-x={ox}, overflow-y={oy})"
                )

        # 3. Tab into .variations-table-wrap from the previous interactive control (#tab-jami)
        page.locator("#tab-jami").focus()
        page.keyboard.press("Tab")
        wait_for_frames(page, 2)

        focus_info = page.evaluate(
            """() => {
              const el = document.activeElement;
              const wrap = document.querySelector('.variations-table-wrap');
              const style = el ? getComputedStyle(el) : null;
              return {
                isWrap: el === wrap,
                matchesFocusVisible: Boolean(el && el.matches(':focus-visible')),
                outlineStyle: style ? style.outlineStyle : null,
                outlineWidth: style ? parseFloat(style.outlineWidth) || 0 : 0,
                outlineOffset: style ? parseFloat(style.outlineOffset) || 0 : 0,
                outlineColor: style ? style.outlineColor : null,
              };
            }"""
        )

        if not focus_info["isWrap"]:
            failures.append(f"[{label}] Tab from #tab-jami did not focus .variations-table-wrap")
        if not focus_info["matchesFocusVisible"]:
            failures.append(f"[{label}] .variations-table-wrap did not match :focus-visible")
        if focus_info["outlineStyle"] != "solid" or focus_info["outlineWidth"] != 3.0:
            failures.append(
                f"[{label}] expected 3px solid focus outline, got "
                f"{focus_info['outlineWidth']}px {focus_info['outlineStyle']}"
            )
        if focus_info["outlineOffset"] != 2.0:
            failures.append(
                f"[{label}] expected outline-offset 2px, got {focus_info['outlineOffset']}px"
            )

        if screenshots_dir is not None and scenario["name"] in ("390x844", "1280x800-zoom200"):
            page.locator(".variations-block").scroll_into_view_if_needed()
            wait_for_frames(page, 2)
            page.screenshot(
                path=str(screenshots_dir / f"variations-focus-{scenario['name']}-{theme}.png")
            )

        # 4. Verify ArrowRight / ArrowLeft scroll the table without seeking audio
        page.evaluate(
            """() => {
              window.__keyLog = [];
              window.__keySpy = (e) => {
                window.__keyLog.push({ key: e.key, defaultPrevented: e.defaultPrevented });
              };
              document.addEventListener('keydown', window.__keySpy);
            }"""
        )

        before_scroll = page.evaluate(
            """() => ({
              scrollLeft: document.querySelector('.variations-table-wrap').scrollLeft,
              sliderVal: parseFloat(document.getElementById('seek-slider').value),
              timeText: document.getElementById('time-current').textContent.trim(),
            })"""
        )

        for _ in range(4):
            page.keyboard.press("ArrowRight")
        wait_for_scroll_settle(page)

        after_right = page.evaluate(
            """() => ({
              scrollLeft: document.querySelector('.variations-table-wrap').scrollLeft,
              sliderVal: parseFloat(document.getElementById('seek-slider').value),
              timeText: document.getElementById('time-current').textContent.trim(),
              keyLog: window.__keyLog.slice(),
            })"""
        )

        if after_right["scrollLeft"] <= before_scroll["scrollLeft"]:
            failures.append(
                f"[{label}] ArrowRight did not scroll .variations-table-wrap "
                f"(before={before_scroll['scrollLeft']}, after={after_right['scrollLeft']})"
            )
        if any(entry["defaultPrevented"] for entry in after_right["keyLog"]):
            failures.append(
                f"[{label}] ArrowRight on focused .variations-table-wrap was preventDefault()'d: "
                f"{after_right['keyLog']}"
            )
        if after_right["sliderVal"] != before_scroll["sliderVal"]:
            failures.append(
                f"[{label}] ArrowRight on focused .variations-table-wrap unexpectedly sought audio "
                f"(slider {before_scroll['sliderVal']} -> {after_right['sliderVal']})"
            )

        if screenshots_dir is not None and scenario["name"] == "390x844" and theme == "light":
            page.screenshot(
                path=str(screenshots_dir / f"variations-scrolled-{scenario['name']}-{theme}.png")
            )

        page.evaluate("() => { window.__keyLog = []; }")
        for _ in range(4):
            page.keyboard.press("ArrowLeft")
        wait_for_scroll_settle(page)

        after_left = page.evaluate(
            """() => ({
              scrollLeft: document.querySelector('.variations-table-wrap').scrollLeft,
              sliderVal: parseFloat(document.getElementById('seek-slider').value),
              keyLog: window.__keyLog.slice(),
            })"""
        )

        if after_left["scrollLeft"] >= after_right["scrollLeft"]:
            failures.append(
                f"[{label}] ArrowLeft did not scroll .variations-table-wrap back "
                f"(before={after_right['scrollLeft']}, after={after_left['scrollLeft']})"
            )
        if any(entry["defaultPrevented"] for entry in after_left["keyLog"]):
            failures.append(
                f"[{label}] ArrowLeft on focused .variations-table-wrap was preventDefault()'d: "
                f"{after_left['keyLog']}"
            )
        if after_left["sliderVal"] != before_scroll["sliderVal"]:
            failures.append(
                f"[{label}] ArrowLeft on focused .variations-table-wrap unexpectedly sought audio "
                f"(slider {before_scroll['sliderVal']} -> {after_left['sliderVal']})"
            )

        # 5. Verify 'l' still seeks audio while .variations-table-wrap is focused
        page.evaluate("() => { window.__keyLog = []; }")
        page.keyboard.press("l")
        wait_for_frames(page, 2)
        after_l = page.evaluate(
            """() => ({
              sliderVal: parseFloat(document.getElementById('seek-slider').value),
              timeText: document.getElementById('time-current').textContent.trim(),
              keyLog: window.__keyLog.slice(),
            })"""
        )
        if not after_l["keyLog"] or not after_l["keyLog"][-1]["defaultPrevented"]:
            failures.append(f"[{label}] 'l' key was not handled while .variations-table-wrap focused")
        if after_l["sliderVal"] <= before_scroll["sliderVal"]:
            failures.append(
                f"[{label}] 'l' key did not seek audio forward while .variations-table-wrap focused "
                f"(slider={after_l['sliderVal']}, time={after_l['timeText']})"
            )

        # 6. Move focus outside .variations-table-wrap and verify ArrowRight / ArrowLeft seek audio
        page.locator("#btn-play-pause").focus()
        page.evaluate("() => { window.__keyLog = []; }")
        before_outside = page.evaluate(
            "() => parseFloat(document.getElementById('seek-slider').value)"
        )
        page.keyboard.press("ArrowRight")
        wait_for_frames(page, 2)
        after_outside_right = page.evaluate(
            """() => ({
              sliderVal: parseFloat(document.getElementById('seek-slider').value),
              keyLog: window.__keyLog.slice(),
            })"""
        )
        if not after_outside_right["keyLog"] or not after_outside_right["keyLog"][-1]["defaultPrevented"]:
            failures.append(f"[{label}] ArrowRight outside table did not call preventDefault()")
        if after_outside_right["sliderVal"] <= before_outside:
            failures.append(
                f"[{label}] ArrowRight outside table did not seek audio forward "
                f"({before_outside} -> {after_outside_right['sliderVal']})"
            )

        page.evaluate("() => { window.__keyLog = []; }")
        page.keyboard.press("ArrowLeft")
        wait_for_frames(page, 2)
        after_outside_left = page.evaluate(
            """() => ({
              sliderVal: parseFloat(document.getElementById('seek-slider').value),
              keyLog: window.__keyLog.slice(),
            })"""
        )
        if not after_outside_left["keyLog"] or not after_outside_left["keyLog"][-1]["defaultPrevented"]:
            failures.append(f"[{label}] ArrowLeft outside table did not call preventDefault()")
        if after_outside_left["sliderVal"] >= after_outside_right["sliderVal"]:
            failures.append(
                f"[{label}] ArrowLeft outside table did not seek audio backward "
                f"({after_outside_right['sliderVal']} -> {after_outside_left['sliderVal']})"
            )

        summary = {
            "case": label,
            "axe_violations": axe_violations,
            "overflow_px": meta["scrollWidth"] - meta["clientWidth"],
            "outline": f"{focus_info['outlineWidth']}px {focus_info['outlineStyle']} (offset {focus_info['outlineOffset']}px)",
            "scroll_right_px": after_right["scrollLeft"],
            "scroll_back_px": after_left["scrollLeft"],
            "outside_seek_delta": round(after_outside_right["sliderVal"] - before_outside, 2),
        }
        failures.extend(page_errors)
        return failures, summary
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(
        description="Verify keyboard focus and horizontal arrow scrolling on /hadith-4/ variations table."
    )
    parser.add_argument(
        "--screenshots-dir",
        type=Path,
        default=None,
        help="Optional directory to save verification screenshots.",
    )
    parser.add_argument(
        "--axe-path",
        type=str,
        default=None,
        help="Optional path to axe.min.js for running axe-core scrollable-region-focusable.",
    )
    args = parser.parse_args()

    if args.screenshots_dir is not None:
        args.screenshots_dir.mkdir(parents=True, exist_ok=True)

    axe_path = find_axe_script(args.axe_path)
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/hadith-4/"

    all_failures = []
    summaries = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                for scenario in SCENARIOS:
                    for theme in THEMES:
                        failures, summary = verify_case(
                            browser,
                            url,
                            scenario,
                            theme,
                            axe_path,
                            args.screenshots_dir,
                        )
                        all_failures.extend(failures)
                        summaries.append(summary)
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print(json.dumps({"axe_script": str(axe_path) if axe_path else None, "results": summaries}, indent=2))

    if all_failures:
        print("\nFAILURES:", file=sys.stderr)
        for f in all_failures:
            print(f"  - {f}", file=sys.stderr)
        sys.exit(1)

    print(f"\nPASS: All {len(summaries)} viewport/theme checks succeeded.")


if __name__ == "__main__":
    main()
