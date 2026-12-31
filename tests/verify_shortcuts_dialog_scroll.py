#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 2.1.1 (Keyboard) and SC 2.4.7
(Focus Visible) on #shortcuts-dialog.

Verifies on both `/` and `/hadith-4/` at `320x256` and `1280x800` (200% font
size) that:
  - Closed `#shortcuts-dialog` remains hidden (`display: none`).
  - Opening `#shortcuts-dialog` focuses `#btn-close-shortcuts` and starts
    `.shortcuts-body` at `scrollTop === 0`.
  - Pressing `Tab` moves focus to `.shortcuts-body` (`role="region"`,
    `tabindex="0"`) with a visible, unclipped focus outline (including under
    `forced-colors: active`).
  - Pressing `ArrowDown`, `PageDown`, `Space`, `PageUp`, and `ArrowUp` scrolls
    `.shortcuts-body` cleanly without closing the dialog or starting audio
    playback, and can reach the bottom of the list.
  - Closing (`Escape`) and reopening (`?`) resets `.shortcuts-body.scrollTop`
    to `0`.

Usage:
  python3 tests/verify_shortcuts_dialog_scroll.py
  python3 tests/verify_shortcuts_dialog_scroll.py --screenshots-dir /tmp/shortcuts_scroll_shots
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

PAGES = [
    {"name": "root", "path": "/index.html", "expected_rows": 13},
    {"name": "hadith-4", "path": "/hadith-4/index.html", "expected_rows": 12},
]

SCENARIOS = [
    {"name": "320x256", "width": 320, "height": 256, "font_size_pct": None},
    {"name": "1280x800-200pct", "width": 1280, "height": 800, "font_size_pct": 200},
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


def inspect_dialog_state(page) -> dict:
    return page.evaluate(
        """() => {
          const dlg = document.getElementById('shortcuts-dialog');
          const body = dlg ? dlg.querySelector('.shortcuts-body') : null;
          const dl = body ? body.querySelector('dl.shortcuts-grid') : null;
          const header = dlg ? dlg.querySelector('.shortcuts-header') : null;
          const audio = document.getElementById('audio-el');
          const active = document.activeElement;
          const dlgStyle = dlg ? getComputedStyle(dlg) : null;
          const bodyStyle = body ? getComputedStyle(body) : null;
          const toObj = (r) => ({
            top: r.top,
            bottom: r.bottom,
            left: r.left,
            right: r.right,
            width: r.width,
            height: r.height,
          });
          return {
            dialogOpen: Boolean(dlg && dlg.open),
            dialogDisplay: dlgStyle ? dlgStyle.display : null,
            dialogRect: dlg ? toObj(dlg.getBoundingClientRect()) : null,
            headerRect: header ? toObj(header.getBoundingClientRect()) : null,
            bodyPresent: Boolean(body),
            bodyRole: body ? body.getAttribute('role') : null,
            bodyAriaLabel: body ? body.getAttribute('aria-label') : null,
            bodyTabIndex: body ? body.getAttribute('tabindex') : null,
            dlInsideBody: Boolean(dl),
            rowCount: dl ? dl.querySelectorAll('.shortcut-row').length : 0,
            scrollTop: body ? body.scrollTop : null,
            scrollHeight: body ? body.scrollHeight : null,
            clientHeight: body ? body.clientHeight : null,
            bodyRect: body ? toObj(body.getBoundingClientRect()) : null,
            outlineStyle: bodyStyle ? bodyStyle.outlineStyle : null,
            outlineWidth: bodyStyle ? parseFloat(bodyStyle.outlineWidth) : 0,
            outlineOffset: bodyStyle ? parseFloat(bodyStyle.outlineOffset) : 0,
            outlineColor: bodyStyle ? bodyStyle.outlineColor : null,
            activeId: active ? active.id : null,
            activeClass: active ? String(active.className || '') : '',
            audioPaused: audio ? audio.paused : true,
          };
        }"""
    )


def wait_for_scroll_settle(page, timeout_ms: int = 1000):
    page.wait_for_timeout(80)
    prev = None
    for _ in range(max(1, timeout_ms // 60)):
        cur = page.evaluate(
            "() => { const b = document.querySelector('#shortcuts-dialog .shortcuts-body'); return b ? b.scrollTop : 0; }"
        )
        if prev is not None and abs(cur - prev) < 0.5:
            return cur
        prev = cur
        page.wait_for_timeout(60)
    return prev


def check_scenario(
    browser,
    base_url: str,
    page_cfg: dict,
    scenario: dict,
    screenshots_dir: Path | None,
    forced_colors: str = "none",
):
    label = f"{page_cfg['name']}@{scenario['name']}"
    if forced_colors == "active":
        label += "[forced-colors]"

    failures = []
    context = browser.new_context(
        viewport={"width": scenario["width"], "height": scenario["height"]},
        reduced_motion="reduce",
        forced_colors=forced_colors,
    )
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())

    try:
        page.goto(f"{base_url}{page_cfg['path']}", wait_until="domcontentloaded")
        page.wait_for_selector("#btn-shortcuts")
        page.evaluate("() => { const a = document.getElementById('audio-el'); if (a) a.muted = true; }")

        if scenario["font_size_pct"] is not None:
            page.evaluate(
                f"() => {{ document.documentElement.style.fontSize = '{scenario['font_size_pct']}%'; }}"
            )
            page.wait_for_timeout(50)

        # 1. Verify closed dialog stays hidden
        initial = inspect_dialog_state(page)
        if initial["dialogOpen"] or initial["dialogDisplay"] != "none":
            failures.append(
                f"[{label}] Closed #shortcuts-dialog must stay hidden: open={initial['dialogOpen']} display={initial['dialogDisplay']!r}"
            )

        # 2. Open dialog via button click
        page.click("#btn-shortcuts")
        page.wait_for_function("() => document.getElementById('shortcuts-dialog')?.open === true")
        page.wait_for_timeout(50)

        opened = inspect_dialog_state(page)
        if not opened["bodyPresent"]:
            failures.append(f"[{label}] Missing .shortcuts-body inside #shortcuts-dialog")
            return failures, opened
        if opened["bodyRole"] != "region" or opened["bodyAriaLabel"] != "Keyboard shortcuts list":
            failures.append(
                f"[{label}] Unexpected region attributes: role={opened['bodyRole']!r} aria-label={opened['bodyAriaLabel']!r}"
            )
        if opened["bodyTabIndex"] != "0":
            failures.append(f"[{label}] Expected tabindex='0' on .shortcuts-body, got {opened['bodyTabIndex']!r}")
        if not opened["dlInsideBody"] or opened["rowCount"] != page_cfg["expected_rows"]:
            failures.append(
                f"[{label}] Expected <dl class='shortcuts-grid'> with {page_cfg['expected_rows']} rows inside .shortcuts-body, "
                f"got dlInsideBody={opened['dlInsideBody']} rowCount={opened['rowCount']}"
            )
        if opened["activeId"] != "btn-close-shortcuts":
            failures.append(
                f"[{label}] Expected initial focus on #btn-close-shortcuts, got id={opened['activeId']!r} class={opened['activeClass']!r}"
            )
        if opened["scrollTop"] != 0:
            failures.append(f"[{label}] Expected initial scrollTop=0, got {opened['scrollTop']}")
        if opened["scrollHeight"] <= opened["clientHeight"]:
            failures.append(
                f"[{label}] Expected .shortcuts-body to overflow vertically in test viewport, "
                f"got scrollHeight={opened['scrollHeight']} <= clientHeight={opened['clientHeight']}"
            )

        # 3. Press Tab to move focus from #btn-close-shortcuts to .shortcuts-body
        page.keyboard.press("Tab")
        page.wait_for_timeout(50)
        focused = inspect_dialog_state(page)
        if "shortcuts-body" not in focused["activeClass"].split():
            failures.append(
                f"[{label}] Tab from #btn-close-shortcuts did not focus .shortcuts-body: "
                f"activeId={focused['activeId']!r} activeClass={focused['activeClass']!r}"
            )

        # 4. Verify visible, unclipped focus outline on .shortcuts-body
        if focused["outlineStyle"] == "none" or focused["outlineWidth"] < 2.0:
            failures.append(
                f"[{label}] Missing visible focus outline on .shortcuts-body: "
                f"style={focused['outlineStyle']!r} width={focused['outlineWidth']} color={focused['outlineColor']!r}"
            )

        pad = focused["outlineWidth"] + max(0.0, focused["outlineOffset"])
        dr = focused["dialogRect"]
        br = focused["bodyRect"]
        if (
            br["top"] - pad < dr["top"] - 0.5
            or br["bottom"] + pad > dr["bottom"] + 0.5
            or br["left"] - pad < dr["left"] - 0.5
            or br["right"] + pad > dr["right"] + 0.5
        ):
            failures.append(
                f"[{label}] .shortcuts-body focus outline clipped by #shortcuts-dialog: "
                f"body={br} pad={pad} dialog={dr}"
            )

        if screenshots_dir is not None and forced_colors == "none":
            screenshots_dir.mkdir(parents=True, exist_ok=True)
            shot_focused = screenshots_dir / f"shortcuts_{page_cfg['name']}_{scenario['name']}_focused.png"
            page.screenshot(path=str(shot_focused), full_page=False)

        if forced_colors == "active":
            # Forced-colors check only needs focus outline verification
            return failures, focused

        # 5. ArrowDown scrolls down without closing dialog or starting audio
        page.keyboard.press("ArrowDown")
        after_arrow_down = wait_for_scroll_settle(page)
        st = inspect_dialog_state(page)
        if not st["dialogOpen"] or not st["audioPaused"]:
            failures.append(f"[{label}] ArrowDown broke modal/audio state: open={st['dialogOpen']} paused={st['audioPaused']}")
        if after_arrow_down <= 0:
            failures.append(f"[{label}] ArrowDown did not scroll .shortcuts-body (scrollTop={after_arrow_down})")

        # 6. PageDown scrolls further down
        page.keyboard.press("PageDown")
        after_page_down = wait_for_scroll_settle(page)
        st = inspect_dialog_state(page)
        if not st["dialogOpen"] or not st["audioPaused"]:
            failures.append(f"[{label}] PageDown broke modal/audio state: open={st['dialogOpen']} paused={st['audioPaused']}")
        if after_page_down <= after_arrow_down:
            failures.append(
                f"[{label}] PageDown did not advance scrollTop ({after_page_down} <= {after_arrow_down})"
            )

        # 7. Space scrolls further down (or stays at bottom) without closing dialog or playing audio
        max_scroll = st["scrollHeight"] - st["clientHeight"]
        page.keyboard.press("Space")
        after_space = wait_for_scroll_settle(page)
        st = inspect_dialog_state(page)
        if not st["dialogOpen"]:
            failures.append(f"[{label}] Space closed #shortcuts-dialog")
        if not st["audioPaused"]:
            failures.append(f"[{label}] Space started audio playback while #shortcuts-dialog was open")
        if after_page_down < max_scroll - 2 and after_space <= after_page_down:
            failures.append(
                f"[{label}] Space did not scroll .shortcuts-body ({after_space} <= {after_page_down}, max={max_scroll})"
            )

        # 8. Reach the very bottom via PageDown
        for _ in range(12):
            cur = inspect_dialog_state(page)
            if cur["scrollTop"] + cur["clientHeight"] >= cur["scrollHeight"] - 2:
                break
            page.keyboard.press("PageDown")
            wait_for_scroll_settle(page)

        at_bottom = inspect_dialog_state(page)
        if at_bottom["scrollTop"] + at_bottom["clientHeight"] < at_bottom["scrollHeight"] - 2:
            failures.append(
                f"[{label}] Could not reach bottom via keyboard: "
                f"scrollTop={at_bottom['scrollTop']} clientHeight={at_bottom['clientHeight']} scrollHeight={at_bottom['scrollHeight']}"
            )

        if screenshots_dir is not None:
            shot_scrolled = screenshots_dir / f"shortcuts_{page_cfg['name']}_{scenario['name']}_scrolled.png"
            page.screenshot(path=str(shot_scrolled), full_page=False)

        # 9. PageUp and ArrowUp scroll back upward without closing dialog
        before_up = at_bottom["scrollTop"]
        page.keyboard.press("PageUp")
        after_page_up = wait_for_scroll_settle(page)
        st = inspect_dialog_state(page)
        if not st["dialogOpen"] or not st["audioPaused"]:
            failures.append(f"[{label}] PageUp broke modal/audio state: open={st['dialogOpen']} paused={st['audioPaused']}")
        if after_page_up >= before_up:
            failures.append(f"[{label}] PageUp did not scroll upward ({after_page_up} >= {before_up})")

        page.keyboard.press("ArrowUp")
        after_arrow_up = wait_for_scroll_settle(page)
        st = inspect_dialog_state(page)
        if not st["dialogOpen"] or not st["audioPaused"]:
            failures.append(f"[{label}] ArrowUp broke modal/audio state: open={st['dialogOpen']} paused={st['audioPaused']}")
        if after_page_up > 0 and after_arrow_up >= after_page_up:
            failures.append(f"[{label}] ArrowUp did not scroll upward ({after_arrow_up} >= {after_page_up})")

        # 10. Close with Escape, reopen with '?', and verify scrollTop resets to 0
        # Ensure we are scrolled down first
        if after_arrow_up == 0:
            page.keyboard.press("ArrowDown")
            wait_for_scroll_settle(page)

        page.keyboard.press("Escape")
        page.wait_for_function("() => document.getElementById('shortcuts-dialog')?.open === false")
        page.keyboard.press("?")
        page.wait_for_function("() => document.getElementById('shortcuts-dialog')?.open === true")
        reopened = inspect_dialog_state(page)
        if reopened["scrollTop"] != 0:
            failures.append(
                f"[{label}] Reopening #shortcuts-dialog did not reset scrollTop to 0 (got {reopened['scrollTop']})"
            )

        summary = {
            "label": label,
            "rows": opened["rowCount"],
            "clientHeight": opened["clientHeight"],
            "scrollHeight": opened["scrollHeight"],
            "afterArrowDown": after_arrow_down,
            "afterPageDown": after_page_down,
            "afterSpace": after_space,
            "bottomScrollTop": at_bottom["scrollTop"],
            "afterPageUp": after_page_up,
            "afterArrowUp": after_arrow_up,
            "reopenedScrollTop": reopened["scrollTop"],
            "outline": f"{focused['outlineWidth']}px {focused['outlineStyle']} {focused['outlineColor']}",
        }
        return failures, summary
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(description="Verify keyboard scrolling inside #shortcuts-dialog.")
    parser.add_argument("--screenshots-dir", type=Path, default=None, help="Directory to save verification screenshots.")
    args = parser.parse_args()

    httpd, port = start_static_server(REPO_ROOT)
    base_url = f"http://127.0.0.1:{port}"
    all_failures = []
    summaries = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for page_cfg in PAGES:
                    for scenario in SCENARIOS:
                        fails, summary = check_scenario(
                            browser, base_url, page_cfg, scenario, args.screenshots_dir
                        )
                        all_failures.extend(fails)
                        summaries.append(summary)

                # Also verify forced-colors focus outline on root 320x256
                fc_fails, fc_summary = check_scenario(
                    browser,
                    base_url,
                    PAGES[0],
                    SCENARIOS[0],
                    screenshots_dir=None,
                    forced_colors="active",
                )
                all_failures.extend(fc_fails)
                summaries.append(
                    {
                        "label": "root@320x256[forced-colors]",
                        "outline": f"{fc_summary['outlineWidth']}px {fc_summary['outlineStyle']} {fc_summary['outlineColor']}",
                    }
                )
            finally:
                browser.close()
    finally:
        httpd.shutdown()

    print(json.dumps({"summaries": summaries, "failures": all_failures}, indent=2))
    if all_failures:
        sys.exit(1)
    print("PASS: #shortcuts-dialog keyboard scrolling and focus visibility verified.")


if __name__ == "__main__":
    main()
