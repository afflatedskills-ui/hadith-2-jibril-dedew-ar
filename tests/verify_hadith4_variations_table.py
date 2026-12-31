#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 1.3.1 (Info and Relationships, Level A)
and RTL header alignment on `/hadith-4/` `table.variations-table`.

Verifies across desktop (1280x800) and mobile (390x844) viewports in both light and
dark themes that:
- `table.variations-table` exposes a non-empty accessible name matching
  `#variations-table-heading` in Chromium's Accessibility Tree.
- Exactly 4 `columnheader` nodes exist in the Accessibility Tree and all 4
  `thead th` elements specify `scope="col"`.
- Exactly 6 `rowheader` nodes exist in the Accessibility Tree and all 6 first-column
  `tbody` comparison labels are `<th scope="row">` elements.
- All 3 Arabic `thead th[lang="ar"]` cells have `dir="rtl"`, logical/right alignment,
  and rendered text flush to the right padding edge of the cell.
- `thead th` retains elevated background and `white-space: nowrap`, while `tbody th`
  uses transparent background, `font-weight: 600`, and `white-space: normal`.

Usage:
  python3 tests/verify_hadith4_variations_table.py
  python3 tests/verify_hadith4_variations_table.py --screenshots-dir /tmp/hadith4-table-screenshots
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

SCENARIOS = [
    {"name": "desktop-1280x800", "width": 1280, "height": 800},
    {"name": "mobile-390x844", "width": 390, "height": 844},
]

THEMES = ("light", "dark")

EXPECTED_TABLE_NAME = "Word-for-Word Differences Across Narrations"
EXPECTED_ROW_HEADERS = [
    "First 40 days",
    "Sending the angel",
    "Soul vs. 4 words",
    "Order of 4 items",
    "The oath",
    "Ending",
]


class QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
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


def inspect_ax_tree(page):
    """Inspect Chromium's full AX tree via CDP for the variations table."""
    cdp = page.context.new_cdp_session(page)
    try:
        tree = cdp.send("Accessibility.getFullAXTree")
    finally:
        cdp.detach()

    nodes = tree.get("nodes", [])
    by_id = {n["nodeId"]: n for n in nodes}

    def role_of(node):
        return (node.get("role") or {}).get("value")

    def name_of(node):
        return ((node.get("name") or {}).get("value") or "").strip()

    tables = [n for n in nodes if role_of(n) == "table" and not n.get("ignored")]
    if not tables:
        return {"table_count": 0, "table_name": "", "columnheaders": [], "rowheaders": []}

    table_node = tables[0]
    columnheaders = []
    rowheaders = []

    stack = list(table_node.get("childIds", []))
    while stack:
        nid = stack.pop(0)
        node = by_id.get(nid)
        if not node:
            continue
        r = role_of(node)
        if not node.get("ignored"):
            if r == "columnheader":
                columnheaders.append(name_of(node))
            elif r == "rowheader":
                rowheaders.append(name_of(node))
        stack.extend(node.get("childIds", []))

    return {
        "table_count": len(tables),
        "table_name": name_of(table_node),
        "columnheaders": columnheaders,
        "rowheaders": rowheaders,
    }


def verify_case(browser, url: str, scenario: dict, theme: str, screenshots_dir: Path | None):
    failures = []
    page_errors = []
    label = f"{scenario['name']}/{theme}"

    context = browser.new_context(
        viewport={"width": scenario["width"], "height": scenario["height"]},
        color_scheme=theme,
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.on("pageerror", lambda err: page_errors.append(f"[{label}] {err}"))
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())

    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector("table.variations-table")
        wait_for_frames(page, 3)

        # 1. Verify Chromium Accessibility Tree semantics
        ax = inspect_ax_tree(page)
        if ax["table_count"] != 1:
            failures.append(f"[{label}] expected 1 AX table node, got {ax['table_count']}")
        if not ax["table_name"] or ax["table_name"] != EXPECTED_TABLE_NAME:
            failures.append(
                f"[{label}] expected AX table name {EXPECTED_TABLE_NAME!r}, got {ax['table_name']!r}"
            )
        if len(ax["columnheaders"]) != 4:
            failures.append(
                f"[{label}] expected 4 AX columnheader nodes, got {len(ax['columnheaders'])}: {ax['columnheaders']}"
            )
        if len(ax["rowheaders"]) != 6:
            failures.append(
                f"[{label}] expected 6 AX rowheader nodes, got {len(ax['rowheaders'])}: {ax['rowheaders']}"
            )
        elif ax["rowheaders"] != EXPECTED_ROW_HEADERS:
            failures.append(
                f"[{label}] unexpected AX rowheader labels: {ax['rowheaders']}"
            )

        # 2. Verify DOM attributes, computed styles, and rendered RTL text alignment
        dom = page.evaluate(
            """() => {
              const table = document.querySelector('table.variations-table');
              const heading = document.getElementById('variations-table-heading');

              const measureTextAlignment = (el) => {
                const style = getComputedStyle(el);
                const cellRect = el.getBoundingClientRect();
                const padLeft = parseFloat(style.paddingLeft) || 0;
                const padRight = parseFloat(style.paddingRight) || 0;
                const range = document.createRange();
                range.selectNodeContents(el);
                const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0);
                const textLeft = rects.length ? Math.min(...rects.map((r) => r.left)) : cellRect.left;
                const textRight = rects.length ? Math.max(...rects.map((r) => r.right)) : cellRect.right;
                const contentLeft = cellRect.left + padLeft;
                const contentRight = cellRect.right - padRight;
                return {
                  text: el.textContent.trim(),
                  tag: el.tagName.toLowerCase(),
                  scope: el.getAttribute('scope'),
                  lang: el.getAttribute('lang'),
                  dir: el.getAttribute('dir'),
                  computedDirection: style.direction,
                  textAlign: style.textAlign,
                  backgroundColor: style.backgroundColor,
                  fontWeight: style.fontWeight,
                  whiteSpace: style.whiteSpace,
                  leftGap: +(textLeft - contentLeft).toFixed(2),
                  rightGap: +(contentRight - textRight).toFixed(2),
                };
              };

              const theadThs = Array.from(table.querySelectorAll('thead th')).map(measureTextAlignment);
              const tbodyThs = Array.from(table.querySelectorAll('tbody th')).map(measureTextAlignment);
              const tbodyFirstCells = Array.from(table.querySelectorAll('tbody tr')).map((tr) => {
                const first = tr.firstElementChild;
                return first ? first.tagName.toLowerCase() : null;
              });

              return {
                ariaLabelledBy: table ? table.getAttribute('aria-labelledby') : null,
                headingText: heading ? heading.textContent.trim() : null,
                theadThs,
                tbodyThs,
                tbodyFirstCells,
              };
            }"""
        )

        if dom["ariaLabelledBy"] != "variations-table-heading":
            failures.append(
                f"[{label}] expected table aria-labelledby='variations-table-heading', got {dom['ariaLabelledBy']!r}"
            )

        if len(dom["theadThs"]) != 4:
            failures.append(f"[{label}] expected 4 thead th elements, got {len(dom['theadThs'])}")
        for th in dom["theadThs"]:
            if th["scope"] != "col":
                failures.append(f"[{label}] thead th {th['text']!r} missing scope='col' (got {th['scope']!r})")
            if th["whiteSpace"] != "nowrap":
                failures.append(f"[{label}] thead th {th['text']!r} expected white-space: nowrap, got {th['whiteSpace']!r}")
            if th["backgroundColor"] in ("rgba(0, 0, 0, 0)", "transparent"):
                failures.append(f"[{label}] thead th {th['text']!r} lost elevated background")

        ar_headers = [th for th in dom["theadThs"] if th["lang"] == "ar"]
        if len(ar_headers) != 3:
            failures.append(f"[{label}] expected 3 Arabic thead th[lang='ar'] elements, got {len(ar_headers)}")
        for th in ar_headers:
            if th["dir"] != "rtl" or th["computedDirection"] != "rtl":
                failures.append(
                    f"[{label}] Arabic thead th {th['text']!r} expected dir='rtl' and computed direction='rtl', "
                    f"got dir={th['dir']!r}, computed={th['computedDirection']!r}"
                )
            if th["textAlign"] not in ("start", "right"):
                failures.append(
                    f"[{label}] Arabic thead th {th['text']!r} expected textAlign 'start' or 'right', "
                    f"got {th['textAlign']!r}"
                )
            if th["rightGap"] > 2.5:
                failures.append(
                    f"[{label}] Arabic thead th {th['text']!r} is not flush right "
                    f"(rightGap={th['rightGap']}px, leftGap={th['leftGap']}px)"
                )

        if dom["tbodyFirstCells"] != ["th"] * 6:
            failures.append(
                f"[{label}] expected all 6 tbody rows to start with <th>, got {dom['tbodyFirstCells']}"
            )
        if len(dom["tbodyThs"]) != 6:
            failures.append(f"[{label}] expected 6 tbody th elements, got {len(dom['tbodyThs'])}")
        for th in dom["tbodyThs"]:
            if th["scope"] != "row":
                failures.append(f"[{label}] tbody th {th['text']!r} missing scope='row' (got {th['scope']!r})")
            if th["backgroundColor"] not in ("rgba(0, 0, 0, 0)", "transparent"):
                failures.append(
                    f"[{label}] tbody th {th['text']!r} should have transparent background, got {th['backgroundColor']!r}"
                )
            if th["fontWeight"] != "600":
                failures.append(
                    f"[{label}] tbody th {th['text']!r} expected font-weight 600, got {th['fontWeight']!r}"
                )
            if th["whiteSpace"] != "normal":
                failures.append(
                    f"[{label}] tbody th {th['text']!r} expected white-space normal, got {th['whiteSpace']!r}"
                )
            if th["textAlign"] not in ("start", "left"):
                failures.append(
                    f"[{label}] tbody th {th['text']!r} expected LTR start/left alignment, got {th['textAlign']!r}"
                )

        if screenshots_dir is not None:
            block = page.locator(".variations-block")
            block.scroll_into_view_if_needed()
            wait_for_frames(page, 2)
            block.screenshot(path=str(screenshots_dir / f"variations-table-{scenario['name']}-{theme}.png"))

        summary = {
            "case": label,
            "table_name": ax["table_name"],
            "columnheaders": len(ax["columnheaders"]),
            "rowheaders": len(ax["rowheaders"]),
            "ar_header_alignment": [
                {
                    "text": th["text"],
                    "textAlign": th["textAlign"],
                    "direction": th["computedDirection"],
                    "rightGap": th["rightGap"],
                    "leftGap": th["leftGap"],
                }
                for th in ar_headers
            ],
        }
        failures.extend(page_errors)
        return failures, summary
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(
        description="Verify semantic table headers and RTL header alignment on /hadith-4/."
    )
    parser.add_argument(
        "--screenshots-dir",
        type=Path,
        default=None,
        help="Optional directory to save verification screenshots.",
    )
    args = parser.parse_args()

    if args.screenshots_dir is not None:
        args.screenshots_dir.mkdir(parents=True, exist_ok=True)

    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/hadith-4/"

    all_failures = []
    summaries = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                for scenario in SCENARIOS:
                    for theme in THEMES:
                        failures, summary = verify_case(
                            browser,
                            url,
                            scenario,
                            theme,
                            args.screenshots_dir,
                        )
                        all_failures.extend(failures)
                        summaries.append(summary)
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print(json.dumps({"results": summaries}, indent=2, ensure_ascii=False))

    if all_failures:
        print("\nFAILURES:", file=sys.stderr)
        for f in all_failures:
            print(f"  - {f}", file=sys.stderr)
        sys.exit(1)

    print(f"\nPASS: All {len(summaries)} viewport/theme checks succeeded.")


if __name__ == "__main__":
    main()
