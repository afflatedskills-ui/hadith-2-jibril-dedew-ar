#!/usr/bin/env python3
"""
Playwright regression check for keyboard scrolling in #shortcuts-dialog
(WCAG 2.2 SC 2.1.1 Keyboard and SC 2.4.7 Focus Visible).

Verifies on both / and /hadith-4/ at 320x256 and 1280x800 (200% font size):
1. Closed #shortcuts-dialog keeps display: none.
2. Opening #shortcuts-dialog focuses #btn-close-shortcuts and resets .shortcuts-body scrollTop to 0.
3. Pressing Tab moves focus to .shortcuts-body (tabindex="0", role="region",
   aria-label="Keyboard shortcuts list") with a visible, unclipped 3px :focus-visible outline.
4. ArrowDown, PageDown, Space, PageUp, and ArrowUp scroll .shortcuts-body smoothly to reach
   all rows without closing the dialog or starting audio playback.
5. Re-opening resets scrollTop to 0, and existing close triggers (Escape, close button, ?,
   and backdrop click) continue to work.
6. Forced-colors mode renders a 3px focus outline on .shortcuts-body:focus-visible.

Usage:
  python3 tests/verify_shortcuts_dialog_scroll.py
  python3 tests/verify_shortcuts_dialog_scroll.py --screenshots-dir /tmp/shortcuts-screenshots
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
    {"name": "1280x800_200pct", "width": 1280, "height": 800, "font_size_pct": 200},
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


def wait_for_layout(page):
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")


def get_dialog_state(page) -> dict:
    return page.evaluate(
        """() => {
          const dlg = document.getElementById('shortcuts-dialog');
          const header = dlg ? dlg.querySelector('.shortcuts-header') : null;
          const body = dlg ? dlg.querySelector('.shortcuts-body') : null;
          const grid = body ? body.querySelector('dl.shortcuts-grid') : null;
          const rows = body ? Array.from(body.querySelectorAll('.shortcut-row')) : [];
          const audio = document.getElementById('audio-el');
          const active = document.activeElement;
          const dlgStyle = dlg ? getComputedStyle(dlg) : null;
          const bodyStyle = body ? getComputedStyle(body) : null;
          const toRect = (el) => {
            if (!el) return null;
            const r = el.getBoundingClientRect();
            return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height };
          };
          const lastRow = rows.length ? rows[rows.length - 1] : null;
          return {
            open: Boolean(dlg && dlg.open),
            dlgDisplay: dlgStyle ? dlgStyle.display : null,
            dlgRect: toRect(dlg),
            headerRect: toRect(header),
            bodyRect: toRect(body),
            lastRowRect: toRect(lastRow),
            hasGrid: Boolean(grid),
            rowCount: rows.length,
            bodyTabIndex: body ? body.getAttribute('tabindex') : null,
            bodyRole: body ? body.getAttribute('role') : null,
            bodyAriaLabel: body ? body.getAttribute('aria-label') : null,
            scrollTop: body ? body.scrollTop : 0,
            scrollHeight: body ? body.scrollHeight : 0,
            clientHeight: body ? body.clientHeight : 0,
            activeId: active ? active.id : null,
            activeClass: active ? String(active.className || '') : '',
            bodyIsFocused: Boolean(body && active === body),
            bodyFocusVisible: Boolean(body && body.matches(':focus-visible')),
            outlineStyle: bodyStyle ? bodyStyle.outlineStyle : null,
            outlineWidth: bodyStyle ? parseFloat(bodyStyle.outlineWidth) : 0,
            outlineOffset: bodyStyle ? parseFloat(bodyStyle.outlineOffset) : 0,
            outlineColor: bodyStyle ? bodyStyle.outlineColor : null,
            audioPaused: audio ? audio.paused : true,
          };
        }"""
    )


def check_page_scenario(browser, base_url: str, page_cfg: dict, scenario: dict, screenshots_dir: Path | None):
    label = f"{page_cfg['name']}@{scenario['name']}"
    failures = []

    context = browser.new_context(
        viewport={"width": scenario["width"], "height": scenario["height"]},
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())

    url = f"{base_url}{page_cfg['path']}"
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector("#btn-shortcuts")
    wait_for_layout(page)

    if scenario["font_size_pct"] is not None:
        page.add_style_tag(content=f"html {{ font-size: {scenario['font_size_pct']}% !important; }}")
        wait_for_layout(page)

    # 1. Closed dialog must remain hidden (display: none)
    closed_st = get_dialog_state(page)
    if closed_st["open"] or closed_st["dlgDisplay"] != "none":
        failures.append(f"[{label}] closed dialog expected display='none', got open={closed_st['open']} display={closed_st['dlgDisplay']!r}")

    # 2. Open dialog via #btn-shortcuts
    page.click("#btn-shortcuts")
    wait_for_layout(page)
    open_st = get_dialog_state(page)

    if not open_st["open"]:
        failures.append(f"[{label}] dialog did not open on #btn-shortcuts click")
        context.close()
        return {"label": label, "passed": False}, failures

    if open_st["activeId"] != "btn-close-shortcuts":
        failures.append(f"[{label}] expected initial focus on #btn-close-shortcuts, got id={open_st['activeId']!r} class={open_st['activeClass']!r}")

    if open_st["scrollTop"] != 0:
        failures.append(f"[{label}] expected initial scrollTop=0, got {open_st['scrollTop']}")

    if not open_st["hasGrid"] or open_st["rowCount"] != page_cfg["expected_rows"]:
        failures.append(f"[{label}] expected dl.shortcuts-grid with {page_cfg['expected_rows']} rows, got hasGrid={open_st['hasGrid']} rows={open_st['rowCount']}")

    if open_st["bodyTabIndex"] != "0" or open_st["bodyRole"] != "region" or open_st["bodyAriaLabel"] != "Keyboard shortcuts list":
        failures.append(
            f"[{label}] unexpected .shortcuts-body attributes: tabindex={open_st['bodyTabIndex']!r} role={open_st['bodyRole']!r} aria-label={open_st['bodyAriaLabel']!r}"
        )

    if open_st["scrollHeight"] <= open_st["clientHeight"]:
        failures.append(f"[{label}] expected .shortcuts-body to overflow (scrollHeight={open_st['scrollHeight']} <= clientHeight={open_st['clientHeight']})")

    # 3. Tab from #btn-close-shortcuts to .shortcuts-body
    page.keyboard.press("Tab")
    wait_for_layout(page)
    focused_st = get_dialog_state(page)

    if not focused_st["bodyIsFocused"]:
        failures.append(f"[{label}] Tab did not move focus to .shortcuts-body (activeId={focused_st['activeId']!r} activeClass={focused_st['activeClass']!r})")

    if not focused_st["bodyFocusVisible"]:
        failures.append(f"[{label}] .shortcuts-body does not match :focus-visible after Tab")

    if focused_st["outlineStyle"] in (None, "none") or focused_st["outlineWidth"] < 3.0:
        failures.append(
            f"[{label}] expected >=3px visible focus outline on .shortcuts-body, got style={focused_st['outlineStyle']!r} width={focused_st['outlineWidth']}"
        )

    # Verify focus outline is not clipped by #shortcuts-dialog (which has overflow: hidden)
    outset = max(0.0, focused_st["outlineWidth"] + focused_st["outlineOffset"])
    dlg_r = focused_st["dlgRect"]
    body_r = focused_st["bodyRect"]
    if (
        body_r["left"] - outset < dlg_r["left"] - 0.5
        or body_r["right"] + outset > dlg_r["right"] + 0.5
        or body_r["top"] - outset < dlg_r["top"] - 0.5
        or body_r["bottom"] + outset > dlg_r["bottom"] + 0.5
    ):
        failures.append(
            f"[{label}] .shortcuts-body focus outline (outset={outset}px) clips outside #shortcuts-dialog: "
            f"body={body_r} dlg={dlg_r}"
        )

    if screenshots_dir is not None:
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(screenshots_dir / f"shortcuts_{page_cfg['name']}_{scenario['name']}_focused.png"))

    # 4. Scroll with ArrowDown, PageDown, Space, then reach bottom, then PageUp and ArrowUp
    scroll_positions = {"initial": focused_st["scrollTop"]}

    page.keyboard.press("ArrowDown")
    wait_for_layout(page)
    st_down = get_dialog_state(page)
    scroll_positions["ArrowDown"] = st_down["scrollTop"]
    if st_down["scrollTop"] <= focused_st["scrollTop"]:
        failures.append(f"[{label}] ArrowDown did not scroll .shortcuts-body (scrollTop={st_down['scrollTop']})")
    if not st_down["open"] or not st_down["audioPaused"]:
        failures.append(f"[{label}] ArrowDown side effect: open={st_down['open']} audioPaused={st_down['audioPaused']}")

    page.keyboard.press("PageDown")
    wait_for_layout(page)
    st_pgdn = get_dialog_state(page)
    scroll_positions["PageDown"] = st_pgdn["scrollTop"]
    if st_pgdn["scrollTop"] <= st_down["scrollTop"]:
        failures.append(f"[{label}] PageDown did not advance scrollTop ({st_down['scrollTop']} -> {st_pgdn['scrollTop']})")
    if not st_pgdn["open"] or not st_pgdn["audioPaused"]:
        failures.append(f"[{label}] PageDown side effect: open={st_pgdn['open']} audioPaused={st_pgdn['audioPaused']}")

    # Reset to top briefly so Space is guaranteed to have room to scroll down
    page.evaluate("() => { document.querySelector('#shortcuts-dialog .shortcuts-body').scrollTop = 0; }")
    wait_for_layout(page)
    page.keyboard.press("Space")
    wait_for_layout(page)
    st_space = get_dialog_state(page)
    scroll_positions["Space"] = st_space["scrollTop"]
    if st_space["scrollTop"] <= 0:
        failures.append(f"[{label}] Space did not scroll .shortcuts-body (scrollTop={st_space['scrollTop']})")
    if not st_space["open"] or not st_space["audioPaused"]:
        failures.append(f"[{label}] Space closed dialog or started audio: open={st_space['open']} audioPaused={st_space['audioPaused']}")

    # Scroll all the way to the bottom with PageDown to confirm last row is reachable
    st_bottom = st_space
    for _ in range(15):
        if st_bottom["scrollTop"] + st_bottom["clientHeight"] >= st_bottom["scrollHeight"] - 2:
            break
        page.keyboard.press("PageDown")
        wait_for_layout(page)
        st_bottom = get_dialog_state(page)
    scroll_positions["bottom"] = st_bottom["scrollTop"]

    if st_bottom["scrollTop"] + st_bottom["clientHeight"] < st_bottom["scrollHeight"] - 2:
        failures.append(
            f"[{label}] could not scroll to bottom: scrollTop={st_bottom['scrollTop']} clientHeight={st_bottom['clientHeight']} scrollHeight={st_bottom['scrollHeight']}"
        )
    if st_bottom["lastRowRect"]["bottom"] > st_bottom["bodyRect"]["bottom"] + 2:
        failures.append(
            f"[{label}] last shortcut row not visible after scrolling to bottom: lastRow.bottom={st_bottom['lastRowRect']['bottom']} > body.bottom={st_bottom['bodyRect']['bottom']}"
        )

    if screenshots_dir is not None and page_cfg["name"] == "root":
        page.wait_for_timeout(250)
        wait_for_layout(page)
        page.screenshot(path=str(screenshots_dir / f"shortcuts_{page_cfg['name']}_{scenario['name']}_scrolled_bottom.png"))

    # Scroll back up with PageUp and ArrowUp
    page.keyboard.press("PageUp")
    wait_for_layout(page)
    st_pgup = get_dialog_state(page)
    scroll_positions["PageUp"] = st_pgup["scrollTop"]
    if st_pgup["scrollTop"] >= st_bottom["scrollTop"]:
        failures.append(f"[{label}] PageUp did not scroll up ({st_bottom['scrollTop']} -> {st_pgup['scrollTop']})")
    if not st_pgup["open"] or not st_pgup["audioPaused"]:
        failures.append(f"[{label}] PageUp side effect: open={st_pgup['open']} audioPaused={st_pgup['audioPaused']}")

    # Ensure there's room for ArrowUp (if PageUp already hit 0, scroll down slightly first)
    if st_pgup["scrollTop"] == 0:
        page.keyboard.press("ArrowDown")
        wait_for_layout(page)
        st_pgup = get_dialog_state(page)

    page.keyboard.press("ArrowUp")
    wait_for_layout(page)
    st_up = get_dialog_state(page)
    scroll_positions["ArrowUp"] = st_up["scrollTop"]
    if st_up["scrollTop"] >= st_pgup["scrollTop"]:
        failures.append(f"[{label}] ArrowUp did not scroll up ({st_pgup['scrollTop']} -> {st_up['scrollTop']})")
    if not st_up["open"] or not st_up["audioPaused"]:
        failures.append(f"[{label}] ArrowUp side effect: open={st_up['open']} audioPaused={st_up['audioPaused']}")

    # Single-key playback shortcut 'k' must remain suppressed while dialog is open
    page.keyboard.press("k")
    wait_for_layout(page)
    st_k = get_dialog_state(page)
    if not st_k["open"] or not st_k["audioPaused"]:
        failures.append(f"[{label}] 'k' shortcut not suppressed while dialog open: open={st_k['open']} audioPaused={st_k['audioPaused']}")

    # 5. Scroll down, close via Escape, re-open via '?' and verify scrollTop resets to 0
    page.keyboard.press("PageDown")
    wait_for_layout(page)
    page.keyboard.press("Escape")
    wait_for_layout(page)
    st_esc = get_dialog_state(page)
    if st_esc["open"]:
        failures.append(f"[{label}] Escape did not close #shortcuts-dialog")

    page.keyboard.press("?")
    wait_for_layout(page)
    st_reopen = get_dialog_state(page)
    if not st_reopen["open"]:
        failures.append(f"[{label}] '?' did not re-open #shortcuts-dialog")
    elif st_reopen["scrollTop"] != 0:
        failures.append(f"[{label}] re-opening #shortcuts-dialog did not reset scrollTop to 0 (got {st_reopen['scrollTop']})")

    # Close via '?'
    page.keyboard.press("?")
    wait_for_layout(page)
    if get_dialog_state(page)["open"]:
        failures.append(f"[{label}] '?' did not toggle #shortcuts-dialog closed")

    # Open via #btn-shortcuts, close via #btn-close-shortcuts
    page.click("#btn-shortcuts")
    wait_for_layout(page)
    page.click("#btn-close-shortcuts")
    wait_for_layout(page)
    if get_dialog_state(page)["open"]:
        failures.append(f"[{label}] #btn-close-shortcuts did not close #shortcuts-dialog")

    # Open via #btn-shortcuts, close via backdrop click
    page.click("#btn-shortcuts")
    wait_for_layout(page)
    page.mouse.click(2, 2)
    wait_for_layout(page)
    if get_dialog_state(page)["open"]:
        failures.append(f"[{label}] backdrop click did not close #shortcuts-dialog")

    context.close()
    summary = {
        "label": label,
        "scrollHeight": open_st["scrollHeight"],
        "clientHeight": open_st["clientHeight"],
        "outlineWidth": focused_st["outlineWidth"],
        "scrollPositions": scroll_positions,
        "passed": len(failures) == 0,
    }
    return summary, failures


def check_forced_colors(browser, base_url: str):
    failures = []
    context = browser.new_context(
        viewport={"width": 320, "height": 256},
        reduced_motion="reduce",
        forced_colors="active",
    )
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())

    page.goto(f"{base_url}/index.html", wait_until="domcontentloaded")
    page.wait_for_selector("#btn-shortcuts")
    page.click("#btn-shortcuts")
    wait_for_layout(page)
    page.keyboard.press("Tab")
    wait_for_layout(page)

    st = get_dialog_state(page)
    if not st["bodyIsFocused"] or not st["bodyFocusVisible"]:
        failures.append("[forced-colors] .shortcuts-body did not receive :focus-visible on Tab")
    if st["outlineStyle"] in (None, "none") or st["outlineWidth"] < 3.0:
        failures.append(
            f"[forced-colors] expected >=3px outline on .shortcuts-body:focus-visible, got style={st['outlineStyle']!r} width={st['outlineWidth']}"
        )

    context.close()
    return {
        "label": "root@forced-colors",
        "outlineStyle": st["outlineStyle"],
        "outlineWidth": st["outlineWidth"],
        "outlineColor": st["outlineColor"],
        "passed": len(failures) == 0,
    }, failures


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
            for page_cfg in PAGES:
                for scenario in SCENARIOS:
                    summary, failures = check_page_scenario(browser, base_url, page_cfg, scenario, screenshots_dir)
                    all_summaries.append(summary)
                    all_failures.extend(failures)

            fc_summary, fc_failures = check_forced_colors(browser, base_url)
            all_summaries.append(fc_summary)
            all_failures.extend(fc_failures)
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
