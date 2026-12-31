#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 2.1.1 Keyboard (Level A) and
SC 2.4.7 Focus Visible (Level AA) on `#shortcuts-dialog`.

Verifies on both `/` and `/hadith-4/` at `320x256` and `1280x800` with 200%
font size that:
- Closed `#shortcuts-dialog` remains hidden (`display: none`).
- Opening `#shortcuts-dialog` focuses `#btn-close-shortcuts` and starts
  `.shortcuts-body` at `scrollTop === 0`.
- `.shortcuts-body` has `tabindex="0"`, `role="region"`,
  `aria-label="Keyboard shortcuts list"`, and wraps `<dl class="shortcuts-grid">`.
- `Tab` moves focus from `#btn-close-shortcuts` to `.shortcuts-body`, which
  displays a visible, unclipped 3px solid `:focus-visible` outline (including
  under `forced-colors: active`).
- `ArrowDown`, `PageDown`, `Space`, `PageUp`, and `ArrowUp` scroll
  `.shortcuts-body` without closing `#shortcuts-dialog` or starting audio.
- Closing (`Escape`, `#btn-close-shortcuts`, backdrop click) works and
  reopening resets `.shortcuts-body` `scrollTop` to `0`.

Usage:
  python3 tests/verify_shortcuts_dialog_scroll.py
  python3 tests/verify_shortcuts_dialog_scroll.py --screenshots-dir /tmp
"""

import argparse
import functools
import http.server
import json
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent

ROUTES = [
    {"name": "root", "path": "/index.html"},
    {"name": "hadith-4", "path": "/hadith-4/index.html"},
]

SCENARIOS = [
    {"name": "320x256", "width": 320, "height": 256, "font_scale_pct": 100},
    {"name": "1280x800-font200", "width": 1280, "height": 800, "font_scale_pct": 200},
]


class QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def copyfile(self, source, outputfile):
        try:
            super().copyfile(source, outputfile)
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


def wait_for_scroll_settle(page, timeout_ms: int = 600):
    page.evaluate(
        """(maxMs) => new Promise((resolve) => {
          const body = document.querySelector('#shortcuts-dialog .shortcuts-body');
          if (!body) { resolve(); return; }
          const start = performance.now();
          let last = body.scrollTop;
          let stableFrames = 0;
          function tick() {
            const now = performance.now();
            const cur = body.scrollTop;
            if (Math.abs(cur - last) < 0.5) {
              stableFrames += 1;
              if (stableFrames >= 4 && now - start >= 80) {
                resolve();
                return;
              }
            } else {
              last = cur;
              stableFrames = 0;
            }
            if (now - start >= maxMs) {
              resolve();
              return;
            }
            requestAnimationFrame(tick);
          }
          requestAnimationFrame(tick);
        })""",
        timeout_ms,
    )


def inspect_dialog_state(page) -> dict:
    return page.evaluate(
        """() => {
          const dialog = document.getElementById('shortcuts-dialog');
          const header = dialog ? dialog.querySelector('.shortcuts-header') : null;
          const body = dialog ? dialog.querySelector('.shortcuts-body') : null;
          const grid = body ? body.querySelector('dl.shortcuts-grid') : null;
          const closeBtn = document.getElementById('btn-close-shortcuts');
          const audio = document.getElementById('audio-el');
          const active = document.activeElement;
          const dialogStyle = dialog ? getComputedStyle(dialog) : null;
          const bodyStyle = body ? getComputedStyle(body) : null;
          const dialogRect = dialog ? dialog.getBoundingClientRect() : null;
          const headerRect = header ? header.getBoundingClientRect() : null;
          const bodyRect = body ? body.getBoundingClientRect() : null;
          const toObj = (r) => r ? {
            top: r.top,
            bottom: r.bottom,
            left: r.left,
            right: r.right,
            width: r.width,
            height: r.height,
          } : null;

          return {
            open: Boolean(dialog && dialog.open),
            dialogDisplay: dialogStyle ? dialogStyle.display : null,
            dialogOverflow: dialogStyle ? dialogStyle.overflow : null,
            dialogBorderTop: dialogStyle ? parseFloat(dialogStyle.borderTopWidth) : 0,
            dialogBorderBottom: dialogStyle ? parseFloat(dialogStyle.borderBottomWidth) : 0,
            dialogBorderLeft: dialogStyle ? parseFloat(dialogStyle.borderLeftWidth) : 0,
            dialogBorderRight: dialogStyle ? parseFloat(dialogStyle.borderRightWidth) : 0,
            activeId: active ? active.id : null,
            activeClass: active ? String(active.className || '') : '',
            isBodyFocused: Boolean(body && active === body),
            isCloseFocused: Boolean(closeBtn && active === closeBtn),
            bodyTabIndex: body ? body.getAttribute('tabindex') : null,
            bodyRole: body ? body.getAttribute('role') : null,
            bodyAriaLabel: body ? body.getAttribute('aria-label') : null,
            hasGridInsideBody: Boolean(grid),
            headerOutsideBody: Boolean(header && body && !body.contains(header)),
            scrollTop: body ? body.scrollTop : 0,
            scrollHeight: body ? body.scrollHeight : 0,
            clientHeight: body ? body.clientHeight : 0,
            outlineStyle: bodyStyle ? bodyStyle.outlineStyle : null,
            outlineWidth: bodyStyle ? parseFloat(bodyStyle.outlineWidth) : 0,
            outlineOffset: bodyStyle ? parseFloat(bodyStyle.outlineOffset) : 0,
            outlineColor: bodyStyle ? bodyStyle.outlineColor : null,
            matchesFocusVisible: Boolean(body && body.matches(':focus-visible')),
            dialogRect: toObj(dialogRect),
            headerRect: toObj(headerRect),
            bodyRect: toObj(bodyRect),
            audioPaused: audio ? audio.paused : true,
          };
        }"""
    )


def check_scenario(browser, base_url: str, route: dict, scenario: dict, screenshots_dir: Path | None):
    failures = []
    label = f"[{route['name']} {scenario['name']}]"

    context = browser.new_context(
        viewport={"width": scenario["width"], "height": scenario["height"]},
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.goto(f"{base_url}{route['path']}", wait_until="networkidle")
    page.wait_for_selector("#btn-shortcuts")

    if scenario["font_scale_pct"] != 100:
        page.add_style_tag(content=f"html {{ font-size: {scenario['font_scale_pct']}%; }}")
    wait_for_frames(page, 2)

    # 1. Closed dialog must remain display: none
    closed_state = inspect_dialog_state(page)
    if closed_state["open"]:
        failures.append(f"{label} Dialog should be closed initially")
    if closed_state["dialogDisplay"] != "none":
        failures.append(
            f"{label} Closed dialog display={closed_state['dialogDisplay']!r}, expected 'none'"
        )

    # 2. Open dialog via button click
    page.click("#btn-shortcuts")
    wait_for_frames(page, 2)
    open_state = inspect_dialog_state(page)

    if not open_state["open"]:
        failures.append(f"{label} Dialog failed to open via #btn-shortcuts")
        context.close()
        return {"route": route["name"], "scenario": scenario["name"], "ok": False}, failures

    if open_state["dialogDisplay"] != "flex":
        failures.append(
            f"{label} Open dialog display={open_state['dialogDisplay']!r}, expected 'flex'"
        )
    if not open_state["isCloseFocused"]:
        failures.append(
            f"{label} Opening dialog focused id={open_state['activeId']!r} class={open_state['activeClass']!r}, expected #btn-close-shortcuts"
        )
    if open_state["scrollTop"] != 0:
        failures.append(f"{label} Initial scrollTop={open_state['scrollTop']}, expected 0")
    if open_state["bodyTabIndex"] != "0":
        failures.append(f"{label} .shortcuts-body tabindex={open_state['bodyTabIndex']!r}, expected '0'")
    if open_state["bodyRole"] != "region":
        failures.append(f"{label} .shortcuts-body role={open_state['bodyRole']!r}, expected 'region'")
    if open_state["bodyAriaLabel"] != "Keyboard shortcuts list":
        failures.append(
            f"{label} .shortcuts-body aria-label={open_state['bodyAriaLabel']!r}, expected 'Keyboard shortcuts list'"
        )
    if not open_state["hasGridInsideBody"]:
        failures.append(f"{label} <dl class='shortcuts-grid'> not found inside .shortcuts-body")
    if not open_state["headerOutsideBody"]:
        failures.append(f"{label} .shortcuts-header must remain outside .shortcuts-body")
    if open_state["scrollHeight"] <= open_state["clientHeight"]:
        failures.append(
            f"{label} Expected vertical overflow in .shortcuts-body, got scrollHeight={open_state['scrollHeight']} <= clientHeight={open_state['clientHeight']}"
        )

    # 3. Tab from #btn-close-shortcuts to .shortcuts-body and verify focus ring
    page.keyboard.press("Tab")
    wait_for_frames(page, 2)
    focused_state = inspect_dialog_state(page)

    if not focused_state["isBodyFocused"]:
        failures.append(
            f"{label} Tab did not move focus to .shortcuts-body (activeId={focused_state['activeId']!r}, activeClass={focused_state['activeClass']!r})"
        )
    if not focused_state["matchesFocusVisible"]:
        failures.append(f"{label} .shortcuts-body did not match :focus-visible after Tab")
    if focused_state["outlineStyle"] != "solid" or focused_state["outlineWidth"] < 3:
        failures.append(
            f"{label} .shortcuts-body focus outline invalid: style={focused_state['outlineStyle']!r}, width={focused_state['outlineWidth']}"
        )

    # Check that focus outline is not clipped by .shortcuts-dialog[open] overflow: hidden
    d_rect = focused_state["dialogRect"]
    b_rect = focused_state["bodyRect"]
    out_extent = max(0.0, focused_state["outlineOffset"] + focused_state["outlineWidth"])
    clip_top = d_rect["top"] + focused_state["dialogBorderTop"]
    clip_bottom = d_rect["bottom"] - focused_state["dialogBorderBottom"]
    clip_left = d_rect["left"] + focused_state["dialogBorderLeft"]
    clip_right = d_rect["right"] - focused_state["dialogBorderRight"]
    if (
        b_rect["top"] - out_extent < clip_top - 0.5
        or b_rect["bottom"] + out_extent > clip_bottom + 0.5
        or b_rect["left"] - out_extent < clip_left - 0.5
        or b_rect["right"] + out_extent > clip_right + 0.5
    ):
        failures.append(
            f"{label} Focus outline on .shortcuts-body is clipped by .shortcuts-dialog padding box"
        )

    if screenshots_dir is not None:
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        page.screenshot(
            path=str(screenshots_dir / f"shortcuts_{route['name']}_{scenario['name']}_focused.png"),
            full_page=False,
        )

    # 4. Scroll down with ArrowDown, PageDown, Space
    scroll_trace = {"start": focused_state["scrollTop"]}

    page.keyboard.press("ArrowDown")
    wait_for_scroll_settle(page)
    st_arrow_down = inspect_dialog_state(page)
    scroll_trace["afterArrowDown"] = st_arrow_down["scrollTop"]
    if st_arrow_down["scrollTop"] <= focused_state["scrollTop"]:
        failures.append(
            f"{label} ArrowDown did not scroll .shortcuts-body ({focused_state['scrollTop']} -> {st_arrow_down['scrollTop']})"
        )
    if not st_arrow_down["open"] or not st_arrow_down["audioPaused"]:
        failures.append(
            f"{label} ArrowDown altered dialog/audio state: open={st_arrow_down['open']}, audioPaused={st_arrow_down['audioPaused']}"
        )

    page.keyboard.press("PageDown")
    wait_for_scroll_settle(page)
    st_page_down = inspect_dialog_state(page)
    scroll_trace["afterPageDown"] = st_page_down["scrollTop"]
    if st_page_down["scrollTop"] <= st_arrow_down["scrollTop"]:
        failures.append(
            f"{label} PageDown did not scroll .shortcuts-body further ({st_arrow_down['scrollTop']} -> {st_page_down['scrollTop']})"
        )
    if not st_page_down["open"] or not st_page_down["audioPaused"]:
        failures.append(
            f"{label} PageDown altered dialog/audio state: open={st_page_down['open']}, audioPaused={st_page_down['audioPaused']}"
        )

    # Reset slightly if already at bottom so Space has room to scroll
    max_scroll = st_page_down["scrollHeight"] - st_page_down["clientHeight"]
    if st_page_down["scrollTop"] >= max_scroll - 2:
        page.evaluate("() => { document.querySelector('#shortcuts-dialog .shortcuts-body').scrollTop = 0; }")
        wait_for_frames(page, 1)
    before_space = inspect_dialog_state(page)["scrollTop"]

    page.keyboard.press("Space")
    wait_for_scroll_settle(page)
    st_space = inspect_dialog_state(page)
    scroll_trace["afterSpace"] = st_space["scrollTop"]
    if not st_space["open"]:
        failures.append(f"{label} Space closed #shortcuts-dialog while .shortcuts-body was focused")
    if not st_space["audioPaused"]:
        failures.append(f"{label} Space started audio playback while #shortcuts-dialog was open")
    if st_space["scrollTop"] <= before_space:
        failures.append(
            f"{label} Space did not scroll .shortcuts-body ({before_space} -> {st_space['scrollTop']})"
        )

    if screenshots_dir is not None:
        page.screenshot(
            path=str(screenshots_dir / f"shortcuts_{route['name']}_{scenario['name']}_scrolled.png"),
            full_page=False,
        )

    # 5. Scroll up with PageUp and ArrowUp
    page.keyboard.press("PageUp")
    wait_for_scroll_settle(page)
    st_page_up = inspect_dialog_state(page)
    scroll_trace["afterPageUp"] = st_page_up["scrollTop"]
    if st_page_up["scrollTop"] >= st_space["scrollTop"]:
        failures.append(
            f"{label} PageUp did not scroll .shortcuts-body up ({st_space['scrollTop']} -> {st_page_up['scrollTop']})"
        )

    if st_page_up["scrollTop"] == 0:
        page.keyboard.press("ArrowDown")
        wait_for_scroll_settle(page)
    before_arrow_up = inspect_dialog_state(page)["scrollTop"]

    page.keyboard.press("ArrowUp")
    wait_for_scroll_settle(page)
    st_arrow_up = inspect_dialog_state(page)
    scroll_trace["afterArrowUp"] = st_arrow_up["scrollTop"]
    if st_arrow_up["scrollTop"] >= before_arrow_up:
        failures.append(
            f"{label} ArrowUp did not scroll .shortcuts-body up ({before_arrow_up} -> {st_arrow_up['scrollTop']})"
        )

    # 6. Verify forced-colors focus ring on .shortcuts-body
    page.emulate_media(forced_colors="active")
    wait_for_frames(page, 2)
    fc_state = inspect_dialog_state(page)
    if fc_state["outlineStyle"] != "solid" or fc_state["outlineWidth"] < 3:
        failures.append(
            f"{label} Forced-colors .shortcuts-body focus outline invalid: style={fc_state['outlineStyle']!r}, width={fc_state['outlineWidth']}"
        )
    page.emulate_media(forced_colors="none")
    wait_for_frames(page, 1)

    # 7. Scroll down, close with Escape, reopen with ?, verify scrollTop resets to 0
    page.evaluate("() => { document.querySelector('#shortcuts-dialog .shortcuts-body').scrollTop = 80; }")
    page.keyboard.press("Escape")
    wait_for_frames(page, 2)
    if inspect_dialog_state(page)["open"]:
        failures.append(f"{label} Escape did not close #shortcuts-dialog")

    page.keyboard.press("?")
    wait_for_frames(page, 2)
    reopened_state = inspect_dialog_state(page)
    if not reopened_state["open"]:
        failures.append(f"{label} '?' did not reopen #shortcuts-dialog")
    if reopened_state["scrollTop"] != 0:
        failures.append(
            f"{label} Reopening #shortcuts-dialog did not reset scrollTop to 0 (got {reopened_state['scrollTop']})"
        )

    # 8. Close with #btn-close-shortcuts
    page.click("#btn-close-shortcuts")
    wait_for_frames(page, 2)
    if inspect_dialog_state(page)["open"]:
        failures.append(f"{label} Clicking #btn-close-shortcuts did not close #shortcuts-dialog")

    # 9. Reopen and close via backdrop click
    page.click("#btn-shortcuts")
    wait_for_frames(page, 2)
    page.mouse.click(2, 2)
    wait_for_frames(page, 2)
    if inspect_dialog_state(page)["open"]:
        failures.append(f"{label} Clicking backdrop did not close #shortcuts-dialog")

    context.close()
    return (
        {
            "route": route["name"],
            "scenario": scenario["name"],
            "scrollHeight": open_state["scrollHeight"],
            "clientHeight": open_state["clientHeight"],
            "outlineWidth": focused_state["outlineWidth"],
            "outlineOffset": focused_state["outlineOffset"],
            "scrollTrace": scroll_trace,
        },
        failures,
    )


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    base_url = f"http://127.0.0.1:{port}"
    all_summaries = []
    all_failures = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
            )
            for route in ROUTES:
                for scenario in SCENARIOS:
                    summary, failures = check_scenario(
                        browser, base_url, route, scenario, screenshots_dir
                    )
                    all_summaries.append(summary)
                    all_failures.extend(failures)
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("SHORTCUTS_DIALOG_SCROLL_SUMMARY=" + json.dumps(all_summaries, indent=2))
    if all_failures:
        print("SHORTCUTS_DIALOG_SCROLL_FAILURES:")
        for f in all_failures:
            print("  -", f)
        return 1

    print("ALL_SHORTCUTS_DIALOG_SCROLL_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots-dir", type=str, default=None)
    args = parser.parse_args()
    screenshots_dir = Path(args.screenshots_dir) if args.screenshots_dir else None
    sys.exit(run_suite(screenshots_dir=screenshots_dir))


if __name__ == "__main__":
    main()
