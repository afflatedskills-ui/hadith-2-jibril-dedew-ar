#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 2.4.11 Focus Not Obscured (Minimum).

Verifies that computed `html` `scroll-padding-top`, `html` `scroll-padding-bottom`,
and `body` `padding-bottom` stay synced to the live rendered heights of
`#sticky-controls` and `.player-dock` across desktop and mobile viewports
(with `.loop-bar` both hidden and active), and that 0% of every focused
transcript link, chunk play button, chunk loop button, and quote loop button
overlaps `#sticky-controls` or `.player-dock` during forward (`Tab`) and
reverse (`Shift+Tab`) keyboard navigation.

Usage:
  python3 tests/verify_focus_visibility.py
  python3 tests/verify_focus_visibility.py --screenshots-dir /tmp
"""

import argparse
import functools
import http.server
import json
import math
import os
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent

VIEWPORTS = [
    (1280, 800),
    (1024, 768),
    (390, 844),
    (320, 640),
]


class QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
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
    handler = functools.partial(QuietHTTPRequestHandler, directory=str(directory))
    httpd = ThreadingTCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


def rect_overlap_area(a: dict, b: dict) -> float:
    x_overlap = max(0.0, min(a["right"], b["right"]) - max(a["left"], b["left"]))
    y_overlap = max(0.0, min(a["bottom"], b["bottom"]) - max(a["top"], b["top"]))
    return x_overlap * y_overlap


def inspect_focus_state(page) -> dict:
    return page.evaluate(
        """() => {
          const el = document.activeElement;
          const sticky = document.getElementById('sticky-controls');
          const dock = document.querySelector('.player-dock');
          const root = document.documentElement;
          const rootStyle = getComputedStyle(root);
          const bodyStyle = getComputedStyle(document.body);
          const toObj = (r) => ({
            top: r.top,
            bottom: r.bottom,
            left: r.left,
            right: r.right,
            width: r.width,
            height: r.height,
          });
          return {
            tag: el ? el.tagName : null,
            id: el ? el.id : null,
            className: el ? String(el.className || '') : '',
            ariaLabel: el ? el.getAttribute('aria-label') : null,
            inTranscript: Boolean(el && el.closest('#transcript-root')),
            inSticky: Boolean(el && sticky && sticky.contains(el)),
            inDock: Boolean(el && dock && dock.contains(el)),
            isSkipLink: Boolean(el && el.classList && el.classList.contains('skip-link')),
            elRect: el ? toObj(el.getBoundingClientRect()) : null,
            stickyRect: sticky ? toObj(sticky.getBoundingClientRect()) : null,
            dockRect: dock ? toObj(dock.getBoundingClientRect()) : null,
            rootFontSize: parseFloat(rootStyle.fontSize) || 16,
            scrollPaddingTop: parseFloat(rootStyle.scrollPaddingTop),
            scrollPaddingBottom: parseFloat(rootStyle.scrollPaddingBottom),
            bodyPaddingBottom: parseFloat(bodyStyle.paddingBottom),
            scrollY: window.scrollY,
          };
        }"""
    )


def check_viewport(browser, url: str, width: int, height: int, screenshots_dir: Path | None):
    failures = []
    summary = []

    context = browser.new_context(
        viewport={"width": width, "height": height},
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.goto(url, wait_until="networkidle")
    page.wait_for_selector(".segment-play-btn")
    page.wait_for_timeout(100)

    # Count expected transcript focusables (links, chunk play, chunk loop, quote loop)
    expected_transcript_focusables = page.evaluate(
        """() => {
          const root = document.getElementById('transcript-root');
          return root.querySelectorAll('a[href], button:not([disabled])').length;
        }"""
    )
    if expected_transcript_focusables == 0:
        failures.append(f"[{width}x{height}] No focusable controls found inside #transcript-root")

    for loop_active in (False, True):
        mode_label = "loop-active" if loop_active else "loop-hidden"

        if loop_active:
            # Activate chunk loop on chunk 1, then pause audio so auto-scroll does not fight Tab
            page.evaluate(
                """() => {
                  const audio = document.getElementById('audio-el');
                  audio.muted = true;
                }"""
            )
            page.click("#toggle-loop")
            page.evaluate("() => document.getElementById('audio-el').pause()")
            page.wait_for_timeout(100)
        else:
            # Ensure loop bar is hidden
            page.evaluate(
                """() => {
                  const clearBtn = document.getElementById('btn-loop-clear');
                  const loopBar = document.getElementById('loop-bar');
                  if (loopBar && !loopBar.hidden && clearBtn) clearBtn.click();
                }"""
            )
            page.wait_for_timeout(100)

        # Verify computed scroll-padding and body padding match live rendered heights
        state = inspect_focus_state(page)
        rem = state["rootFontSize"]
        expected_scroll_pad_top = math.ceil(state["stickyRect"]["height"]) + 0.75 * rem
        expected_scroll_pad_bottom = math.ceil(state["dockRect"]["height"]) + 1.0 * rem
        expected_body_pad_bottom = math.ceil(state["dockRect"]["height"]) + 1.5 * rem
        if abs(state["scrollPaddingTop"] - expected_scroll_pad_top) > 1.5:
            failures.append(
                f"[{width}x{height} {mode_label}] scroll-padding-top={state['scrollPaddingTop']:.1f}px, expected {expected_scroll_pad_top:.1f}px"
            )
        if abs(state["scrollPaddingBottom"] - expected_scroll_pad_bottom) > 1.5:
            failures.append(
                f"[{width}x{height} {mode_label}] scroll-padding-bottom={state['scrollPaddingBottom']:.1f}px, expected {expected_scroll_pad_bottom:.1f}px"
            )
        if abs(state["bodyPaddingBottom"] - expected_body_pad_bottom) > 1.5:
            failures.append(
                f"[{width}x{height} {mode_label}] body padding-bottom={state['bodyPaddingBottom']:.1f}px, expected {expected_body_pad_bottom:.1f}px"
            )

        # Verify scroll-padding exceeds actual bar heights
        if state["scrollPaddingTop"] < state["stickyRect"]["height"]:
            failures.append(
                f"[{width}x{height} {mode_label}] scroll-padding-top ({state['scrollPaddingTop']}) < sticky height ({state['stickyRect']['height']})"
            )
        if state["scrollPaddingBottom"] < state["dockRect"]["height"]:
            failures.append(
                f"[{width}x{height} {mode_label}] scroll-padding-bottom ({state['scrollPaddingBottom']}) < dock height ({state['dockRect']['height']})"
            )

        # Capture total focusable count in document for bounded tabbing
        total_focusables = page.evaluate(
            """() => {
              const els = Array.from(document.querySelectorAll('a[href], button:not([disabled]), input:not([disabled])'));
              return els.filter((el) => {
                if (el.closest('dialog:not([open])')) return false;
                if (el.closest('[hidden]')) return false;
                const s = getComputedStyle(el);
                return s.display !== 'none' && s.visibility !== 'hidden';
              }).length;
            }"""
        )

        # --- Forward Tab pass ---
        page.evaluate("() => { window.scrollTo(0, 0); if (document.activeElement) document.activeElement.blur(); }")
        page.locator("#yt-source-link").focus()
        fwd_checked = 0
        fwd_overlaps = 0
        screenshot_taken = False

        for _ in range(total_focusables + 5):
            page.keyboard.press("Tab")
            st = inspect_focus_state(page)
            if not st["elRect"] or st["inSticky"] or st["inDock"] or st["isSkipLink"]:
                continue
            if not st["inTranscript"] and st["id"] != "yt-source-link":
                continue

            el_area = st["elRect"]["width"] * st["elRect"]["height"]
            if el_area <= 0:
                continue

            fwd_checked += 1
            sticky_overlap = rect_overlap_area(st["elRect"], st["stickyRect"])
            dock_overlap = rect_overlap_area(st["elRect"], st["dockRect"])
            if sticky_overlap > 0.5 or dock_overlap > 0.5:
                fwd_overlaps += 1
                pct = max(sticky_overlap, dock_overlap) / el_area * 100.0
                failures.append(
                    f"[{width}x{height} {mode_label} Tab] Overlap {pct:.1f}% on <{st['tag']} class={st['className']!r} aria-label={st['ariaLabel']!r}> "
                    f"el=({st['elRect']['top']:.1f}..{st['elRect']['bottom']:.1f}) "
                    f"sticky=(0..{st['stickyRect']['bottom']:.1f}) dock=({st['dockRect']['top']:.1f}..{height})"
                )

            if (
                screenshots_dir is not None
                and loop_active
                and not screenshot_taken
                and width in (1280, 390)
                and st["inTranscript"]
                and fwd_checked >= 12
            ):
                shot_path = screenshots_dir / f"focus_verified_{width}x{height}_loop_active.png"
                page.screenshot(path=str(shot_path), full_page=False)
                screenshot_taken = True

            # Stop once we reach the player dock
            if st["inDock"]:
                break

        # --- Reverse Shift+Tab pass ---
        # Start from the always-visible seek slider inside the player dock at bottom of page
        page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
        page.locator("#seek-slider").focus()
        rev_checked = 0
        rev_overlaps = 0

        for _ in range(total_focusables + 5):
            page.keyboard.press("Shift+Tab")
            st = inspect_focus_state(page)
            if not st["elRect"] or st["inSticky"] or st["inDock"] or st["isSkipLink"]:
                if st["id"] == "yt-source-link":
                    pass
                else:
                    continue
            if not st["inTranscript"] and st["id"] != "yt-source-link":
                continue

            el_area = st["elRect"]["width"] * st["elRect"]["height"]
            if el_area <= 0:
                continue

            rev_checked += 1
            sticky_overlap = rect_overlap_area(st["elRect"], st["stickyRect"])
            dock_overlap = rect_overlap_area(st["elRect"], st["dockRect"])
            if sticky_overlap > 0.5 or dock_overlap > 0.5:
                rev_overlaps += 1
                pct = max(sticky_overlap, dock_overlap) / el_area * 100.0
                failures.append(
                    f"[{width}x{height} {mode_label} Shift+Tab] Overlap {pct:.1f}% on <{st['tag']} class={st['className']!r} aria-label={st['ariaLabel']!r}> "
                    f"el=({st['elRect']['top']:.1f}..{st['elRect']['bottom']:.1f}) "
                    f"sticky=(0..{st['stickyRect']['bottom']:.1f}) dock=({st['dockRect']['top']:.1f}..{height})"
                )

            if st["id"] == "yt-source-link":
                break

        if fwd_checked < expected_transcript_focusables:
            failures.append(
                f"[{width}x{height} {mode_label}] Forward Tab only checked {fwd_checked} < {expected_transcript_focusables} transcript focusables"
            )
        if rev_checked < expected_transcript_focusables:
            failures.append(
                f"[{width}x{height} {mode_label}] Reverse Shift+Tab only checked {rev_checked} < {expected_transcript_focusables} transcript focusables"
            )

        summary.append(
            {
                "viewport": f"{width}x{height}",
                "mode": mode_label,
                "stickyHeight": round(state["stickyRect"]["height"], 1),
                "dockHeight": round(state["dockRect"]["height"], 1),
                "scrollPaddingTop": round(state["scrollPaddingTop"], 1),
                "scrollPaddingBottom": round(state["scrollPaddingBottom"], 1),
                "fwdChecked": fwd_checked,
                "fwdOverlaps": fwd_overlaps,
                "revChecked": rev_checked,
                "revOverlaps": rev_overlaps,
            }
        )

    context.close()
    return summary, failures


def position_control_above_dock(page, selector: str):
    """Scroll the target control so its bottom sits ~18px above .player-dock, then focus it."""
    page.evaluate(
        """(sel) => {
          const el = document.querySelector(sel);
          const dock = document.querySelector('.player-dock');
          if (!el || !dock) throw new Error('Missing element or dock for ' + sel);
          const elRect = el.getBoundingClientRect();
          const dockRect = dock.getBoundingClientRect();
          const targetBottom = dockRect.top - 18;
          const delta = elRect.bottom - targetBottom;
          window.scrollBy({ top: delta, behavior: 'auto' });
          el.focus({ preventScroll: true });
        }""",
        selector,
    )


def inspect_cold_load_state(page) -> dict:
    return page.evaluate(
        """() => {
          const el = document.activeElement;
          const sticky = document.getElementById('sticky-controls');
          const dock = document.querySelector('.player-dock');
          const audio = document.getElementById('audio-el');
          const loopBar = document.getElementById('loop-bar');
          const alertBar = document.getElementById('player-alert');
          const badge = document.getElementById('active-chunk-badge');
          const activeCard = document.querySelector('.segment-card.is-active');
          const toObj = (r) => ({
            top: r.top,
            bottom: r.bottom,
            left: r.left,
            right: r.right,
            width: r.width,
            height: r.height,
          });
          return {
            activeTag: el ? el.tagName : null,
            activeClass: el ? String(el.className || '') : '',
            activeAriaLabel: el ? el.getAttribute('aria-label') : null,
            activeCardId: activeCard ? activeCard.id : null,
            badgeText: badge ? badge.textContent.trim() : '',
            loopBarVisible: Boolean(loopBar && !loopBar.hidden),
            alertVisible: Boolean(alertBar && !alertBar.hidden),
            audioReadyState: audio ? audio.readyState : -1,
            audioSeeking: audio ? Boolean(audio.seeking) : false,
            audioCurrentTime: audio ? audio.currentTime : -1,
            elRect: el ? toObj(el.getBoundingClientRect()) : null,
            stickyRect: sticky ? toObj(sticky.getBoundingClientRect()) : null,
            dockRect: dock ? toObj(dock.getBoundingClientRect()) : null,
          };
        }"""
    )


def check_cold_load_dock_expansion(browser, base_url: str, route_label: str, route_path: str, screenshots_dir: Path | None):
    failures = []
    summary = []
    url = f"{base_url}{route_path}"
    width, height = 1280, 800

    def open_cold_page():
        context = browser.new_context(
            viewport={"width": width, "height": height},
            reduced_motion="reduce",
        )
        page = context.new_page()
        page.goto(url, wait_until="networkidle")
        page.wait_for_selector("#chunk-2 .segment-loop-btn")
        page.wait_for_timeout(100)
        page.evaluate(
            """() => {
              const audio = document.getElementById('audio-el');
              if (audio) audio.muted = true;
            }"""
        )
        return context, page

    def verify_no_overlap(label: str, st: dict):
        el_rect = st["elRect"]
        if not el_rect or el_rect["width"] * el_rect["height"] <= 0:
            failures.append(f"[{route_label} {label}] Active element has zero area: {st}")
            return 0.0, 0.0
        el_area = el_rect["width"] * el_rect["height"]
        sticky_overlap = rect_overlap_area(el_rect, st["stickyRect"])
        dock_overlap = rect_overlap_area(el_rect, st["dockRect"])
        sticky_pct = sticky_overlap / el_area * 100.0
        dock_pct = dock_overlap / el_area * 100.0
        if sticky_overlap > 0.5 or dock_overlap > 0.5:
            failures.append(
                f"[{route_label} {label}] Overlap sticky={sticky_pct:.1f}% dock={dock_pct:.1f}% "
                f"on <{st['activeTag']} class={st['activeClass']!r} aria-label={st['activeAriaLabel']!r}> "
                f"el=({el_rect['top']:.1f}..{el_rect['bottom']:.1f}) "
                f"sticky=(0..{st['stickyRect']['bottom']:.1f}) dock=({st['dockRect']['top']:.1f}..{height})"
            )
        return sticky_pct, dock_pct

    def wait_for_audio_settle(page):
        page.wait_for_function(
            """() => {
              const a = document.getElementById('audio-el');
              return a && a.readyState >= 1 && !a.seeking;
            }""",
            timeout=10000,
        )
        # Allow a few rAF/timeupdate ticks to verify syncUI() does not snap activeSegIdx back to 0
        page.wait_for_timeout(350)

    # Scenario 1: Cold load + Enter on #chunk-2 .segment-loop-btn
    ctx, page = open_cold_page()
    try:
        pre = inspect_cold_load_state(page)
        if pre["audioReadyState"] != 0:
            failures.append(f"[{route_label} enter-chunk-2-loop] Expected cold-load readyState=0, got {pre['audioReadyState']}")
        position_control_above_dock(page, "#chunk-2 .segment-loop-btn")
        page.keyboard.press("Enter")
        page.wait_for_function("() => !document.getElementById('loop-bar').hidden", timeout=5000)
        wait_for_audio_settle(page)
        st = inspect_cold_load_state(page)
        sticky_pct, dock_pct = verify_no_overlap("enter-chunk-2-loop", st)
        if st["activeCardId"] != "chunk-2" or not st["badgeText"].startswith("Chunk 3 /"):
            failures.append(
                f"[{route_label} enter-chunk-2-loop] Active chunk drifted: card={st['activeCardId']!r} badge={st['badgeText']!r}"
            )
        if screenshots_dir is not None:
            page.screenshot(path=str(screenshots_dir / f"cold_load_{route_label}_enter_chunk2.png"), full_page=False)
        summary.append({
            "route": route_label,
            "scenario": "enter-chunk-2-loop",
            "activeCardId": st["activeCardId"],
            "badgeText": st["badgeText"],
            "stickyOverlapPct": round(sticky_pct, 1),
            "dockOverlapPct": round(dock_pct, 1),
        })
    finally:
        ctx.close()

    # Scenario 2: Cold load + R on #chunk-1 .segment-play-btn
    ctx, page = open_cold_page()
    try:
        pre = inspect_cold_load_state(page)
        if pre["audioReadyState"] != 0:
            failures.append(f"[{route_label} key-r-chunk-1-play] Expected cold-load readyState=0, got {pre['audioReadyState']}")
        position_control_above_dock(page, "#chunk-1 .segment-play-btn")
        page.keyboard.press("r")
        page.wait_for_function("() => !document.getElementById('loop-bar').hidden", timeout=5000)
        wait_for_audio_settle(page)
        st = inspect_cold_load_state(page)
        sticky_pct, dock_pct = verify_no_overlap("key-r-chunk-1-play", st)
        if st["activeCardId"] != "chunk-0" or not st["badgeText"].startswith("Chunk 1 /"):
            failures.append(
                f"[{route_label} key-r-chunk-1-play] Active chunk drifted: card={st['activeCardId']!r} badge={st['badgeText']!r}"
            )
        summary.append({
            "route": route_label,
            "scenario": "key-r-chunk-1-play",
            "activeCardId": st["activeCardId"],
            "badgeText": st["badgeText"],
            "stickyOverlapPct": round(sticky_pct, 1),
            "dockOverlapPct": round(dock_pct, 1),
        })
    finally:
        ctx.close()

    # Scenario 3: Cold load + Auto-scroll off + Enter on #chunk-2 .segment-loop-btn
    ctx, page = open_cold_page()
    try:
        page.click("#toggle-autoscroll")
        page.wait_for_function(
            "() => document.getElementById('toggle-autoscroll').getAttribute('aria-pressed') === 'false'",
            timeout=5000,
        )
        pre = inspect_cold_load_state(page)
        if pre["audioReadyState"] != 0:
            failures.append(f"[{route_label} autoscroll-off-loop] Expected cold-load readyState=0, got {pre['audioReadyState']}")
        position_control_above_dock(page, "#chunk-2 .segment-loop-btn")
        page.keyboard.press("Enter")
        page.wait_for_function("() => !document.getElementById('loop-bar').hidden", timeout=5000)
        wait_for_audio_settle(page)
        st = inspect_cold_load_state(page)
        sticky_pct, dock_pct = verify_no_overlap("autoscroll-off-loop", st)
        if st["activeCardId"] != "chunk-2" or not st["badgeText"].startswith("Chunk 3 /"):
            failures.append(
                f"[{route_label} autoscroll-off-loop] Active chunk drifted: card={st['activeCardId']!r} badge={st['badgeText']!r}"
            )
        summary.append({
            "route": route_label,
            "scenario": "autoscroll-off-loop",
            "activeCardId": st["activeCardId"],
            "badgeText": st["badgeText"],
            "stickyOverlapPct": round(sticky_pct, 1),
            "dockOverlapPct": round(dock_pct, 1),
        })
    finally:
        ctx.close()

    # Scenario 4: Trigger #player-alert via mocked failed transcript-vowels.json fetch
    ctx, page = open_cold_page()
    try:
        page.route(
            "**/data/transcript-vowels.json",
            lambda route: route.fulfill(status=500, content_type="text/plain", body="Internal Server Error"),
        )
        position_control_above_dock(page, "#chunk-1 .segment-play-btn")
        page.keyboard.press("v")
        page.wait_for_function("() => !document.getElementById('player-alert').hidden", timeout=5000)
        page.wait_for_timeout(100)
        st = inspect_cold_load_state(page)
        sticky_pct, dock_pct = verify_no_overlap("player-alert-vowels-failure", st)
        if not st["alertVisible"]:
            failures.append(f"[{route_label} player-alert-vowels-failure] Expected #player-alert to be visible")
        if screenshots_dir is not None and route_label == "root":
            page.screenshot(path=str(screenshots_dir / "cold_load_root_player_alert.png"), full_page=False)
        summary.append({
            "route": route_label,
            "scenario": "player-alert-vowels-failure",
            "alertVisible": st["alertVisible"],
            "stickyOverlapPct": round(sticky_pct, 1),
            "dockOverlapPct": round(dock_pct, 1),
        })
    finally:
        ctx.close()

    return summary, failures


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    base_url = f"http://127.0.0.1:{port}"
    url = f"{base_url}/index.html"
    all_summaries = []
    cold_load_summaries = []
    all_failures = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
            )
            for width, height in VIEWPORTS:
                summary, failures = check_viewport(browser, url, width, height, screenshots_dir)
                all_summaries.extend(summary)
                all_failures.extend(failures)

            for route_label, route_path in (("root", "/"), ("hadith-4", "/hadith-4/")):
                cl_summary, cl_failures = check_cold_load_dock_expansion(
                    browser, base_url, route_label, route_path, screenshots_dir
                )
                cold_load_summaries.extend(cl_summary)
                all_failures.extend(cl_failures)

            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("FOCUS_VISIBILITY_SUMMARY=" + json.dumps(all_summaries, indent=2))
    print("COLD_LOAD_DOCK_EXPANSION_SUMMARY=" + json.dumps(cold_load_summaries, indent=2))
    if all_failures:
        print("FOCUS_VISIBILITY_FAILURES:")
        for f in all_failures:
            print("  -", f)
        return 1

    print("ALL_FOCUS_VISIBILITY_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots-dir", type=str, default=None)
    args = parser.parse_args()
    screenshots_dir = Path(args.screenshots_dir) if args.screenshots_dir else None
    sys.exit(run_suite(screenshots_dir=screenshots_dir))


if __name__ == "__main__":
    main()
