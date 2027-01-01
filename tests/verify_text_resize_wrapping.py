#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 1.4.4 Resize Text wrapping of
lazy-loaded Arabic .visual-note badges, #shortcuts-dialog .shortcut-row items,
and /hadith-4/ .dorar-links anchors (plus SC 2.4.4 descriptive link labels).

Verifies:
1. At 390x844 with html { font-size: 200% }:
   - All 82 lazy-loaded Arabic .visual-note spans stay within [0, 390] with zero clipping.
   - Document has 0px horizontal overflow (scrollWidth <= innerWidth).
   - #shortcuts-dialog has scrollWidth <= clientWidth across all 13 .shortcut-row items,
     and every row, <dt>, and <dd> stays within the dialog bounds.
2. At 320x256 (400% zoom reflow) and 1280x800 (desktop):
   - Zero horizontal overflow on the document with visual notes enabled.
   - All 82 .visual-note rects stay within [0, viewportWidth].
   - #shortcuts-dialog has scrollWidth <= clientWidth across all 13 rows.
3. On /hadith-4/ with html { font-size: 200% } across 390x844, 375x667, 320x568, and 1280x800:
   - Zero horizontal overflow on the document (scrollWidth <= innerWidth).
   - All .dorar-links a rects stay within [0, viewportWidth] and within .dorar-section.
   - .dorar-links a elements use descriptive labels matching the header links rather than raw URLs.

Usage:
  python3 tests/verify_text_resize_wrapping.py
  python3 tests/verify_text_resize_wrapping.py --screenshot-dir /tmp/text-resize-screenshots
"""

import argparse
import functools
import http.server
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_ARABIC_NOTES = 82
EXPECTED_SHORTCUT_ROWS = 13
EXPECTED_DORAR_LINK_LABELS = [
    "Dorar (Bukhari 3208)",
    "Dorar Origins (Bukhari & Muslim)",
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


def wait_for_layout(page):
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")


def check_scenario(browser, url: str, scenario: dict, screenshot_dir: Path | None, prefix: str, failures: list[str], page_errors: list[str]):
    name = scenario["name"]
    width = scenario["width"]
    height = scenario["height"]
    font_size_pct = scenario.get("font_size_pct")

    context = browser.new_context(
        viewport={"width": width, "height": height},
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.on("pageerror", lambda err: page_errors.append(f"[{name}] {err}"))
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())

    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector(".segment-card")
        page.wait_for_selector(".word[data-widx='0']")

        if font_size_pct is not None:
            page.add_style_tag(content=f"html {{ font-size: {font_size_pct}% !important; }}")
            wait_for_layout(page)

        # 1. Lazy-load visual notes and check all 82 Arabic .visual-note rects
        page.click("#toggle-notes")
        page.wait_for_function(
            f"() => document.body.classList.contains('show-notes') && document.querySelectorAll('.visual-note').length === {EXPECTED_ARABIC_NOTES}",
            timeout=10000,
        )
        wait_for_layout(page)

        notes_metrics = page.evaluate(
            """() => {
                const innerWidth = window.innerWidth;
                const docScrollWidth = document.documentElement.scrollWidth;
                const notes = Array.from(document.querySelectorAll('.visual-note')).map((el, idx) => {
                    const r = el.getBoundingClientRect();
                    return {
                        idx,
                        text: (el.textContent || '').trim(),
                        left: r.left,
                        right: r.right,
                        width: r.width,
                        height: r.height,
                    };
                });
                return { innerWidth, docScrollWidth, notes };
            }"""
        )

        if len(notes_metrics["notes"]) != EXPECTED_ARABIC_NOTES:
            failures.append(
                f"[{name}] expected {EXPECTED_ARABIC_NOTES} .visual-note elements, got {len(notes_metrics['notes'])}"
            )

        if notes_metrics["docScrollWidth"] > notes_metrics["innerWidth"] + 0.5:
            failures.append(
                f"[{name}] page horizontal overflow with notes enabled: "
                f"scrollWidth={notes_metrics['docScrollWidth']} > innerWidth={notes_metrics['innerWidth']}"
            )

        clipped_notes = []
        for note in notes_metrics["notes"]:
            if note["left"] < -0.5 or note["right"] > notes_metrics["innerWidth"] + 0.5:
                clipped_notes.append(note)

        if clipped_notes:
            worst = min(clipped_notes, key=lambda n: min(n["left"], notes_metrics["innerWidth"] - n["right"]))
            failures.append(
                f"[{name}] {len(clipped_notes)} .visual-note badge(s) clip outside [0, {notes_metrics['innerWidth']}]; "
                f"worst idx={worst['idx']} left={worst['left']:.1f} right={worst['right']:.1f} text={worst['text']!r}"
            )

        if screenshot_dir:
            # Scroll to a note containing MUBASHER.ALJAZEERA.NET if present so screenshot shows wrapped handle
            page.evaluate(
                """() => {
                    const target = Array.from(document.querySelectorAll('.visual-note'))
                        .find((el) => (el.textContent || '').includes('MUBASHER.ALJAZEERA.NET'));
                    if (target) {
                        target.scrollIntoView({ block: 'center', behavior: 'instant' });
                    }
                }"""
            )
            wait_for_layout(page)
            page.screenshot(path=str(screenshot_dir / f"{prefix}{name}-visual-notes.png"))

        # 2. Open #shortcuts-dialog and verify zero horizontal overflow across all 13 rows
        page.click("#btn-shortcuts")
        page.wait_for_function(
            "() => { const d = document.getElementById('shortcuts-dialog'); return d && d.open; }",
            timeout=5000,
        )
        wait_for_layout(page)

        dialog_metrics = page.evaluate(
            """() => {
                const dlg = document.getElementById('shortcuts-dialog');
                const dlgRect = dlg.getBoundingClientRect();
                const rows = Array.from(dlg.querySelectorAll('.shortcut-row')).map((row, idx) => {
                    const rr = row.getBoundingClientRect();
                    const dt = row.querySelector('dt');
                    const dd = row.querySelector('dd');
                    const dtr = dt ? dt.getBoundingClientRect() : null;
                    const ddr = dd ? dd.getBoundingClientRect() : null;
                    return {
                        idx,
                        dtText: dt ? (dt.textContent || '').trim() : '',
                        ddText: dd ? (dd.textContent || '').trim() : '',
                        rowLeft: rr.left,
                        rowRight: rr.right,
                        rowScrollWidth: row.scrollWidth,
                        rowClientWidth: row.clientWidth,
                        dtLeft: dtr ? dtr.left : 0,
                        dtRight: dtr ? dtr.right : 0,
                        ddLeft: ddr ? ddr.left : 0,
                        ddRight: ddr ? ddr.right : 0,
                    };
                });
                return {
                    innerWidth: window.innerWidth,
                    docScrollWidth: document.documentElement.scrollWidth,
                    dlgLeft: dlgRect.left,
                    dlgRight: dlgRect.right,
                    dlgScrollWidth: dlg.scrollWidth,
                    dlgClientWidth: dlg.clientWidth,
                    rows,
                };
            }"""
        )

        if len(dialog_metrics["rows"]) != EXPECTED_SHORTCUT_ROWS:
            failures.append(
                f"[{name}] expected {EXPECTED_SHORTCUT_ROWS} .shortcut-row items, got {len(dialog_metrics['rows'])}"
            )

        if dialog_metrics["dlgScrollWidth"] > dialog_metrics["dlgClientWidth"] + 0.5:
            failures.append(
                f"[{name}] #shortcuts-dialog overflows horizontally: "
                f"scrollWidth={dialog_metrics['dlgScrollWidth']} > clientWidth={dialog_metrics['dlgClientWidth']}"
            )

        if dialog_metrics["dlgLeft"] < -0.5 or dialog_metrics["dlgRight"] > dialog_metrics["innerWidth"] + 0.5:
            failures.append(
                f"[{name}] #shortcuts-dialog outside viewport [0, {dialog_metrics['innerWidth']}]: "
                f"left={dialog_metrics['dlgLeft']:.1f}, right={dialog_metrics['dlgRight']:.1f}"
            )

        for row in dialog_metrics["rows"]:
            if row["rowScrollWidth"] > row["rowClientWidth"] + 1.0:
                failures.append(
                    f"[{name}] .shortcut-row[{row['idx']}] ({row['dtText']!r}) overflows horizontally: "
                    f"scrollWidth={row['rowScrollWidth']} > clientWidth={row['rowClientWidth']}"
                )
            if row["dtLeft"] < dialog_metrics["dlgLeft"] - 0.5 or row["dtRight"] > dialog_metrics["dlgRight"] + 0.5:
                failures.append(
                    f"[{name}] .shortcut-row[{row['idx']}] <dt> ({row['dtText']!r}) clips outside dialog: "
                    f"dt=[{row['dtLeft']:.1f}, {row['dtRight']:.1f}] vs dlg=[{dialog_metrics['dlgLeft']:.1f}, {dialog_metrics['dlgRight']:.1f}]"
                )
            if row["ddLeft"] < dialog_metrics["dlgLeft"] - 0.5 or row["ddRight"] > dialog_metrics["dlgRight"] + 0.5:
                failures.append(
                    f"[{name}] .shortcut-row[{row['idx']}] <dd> ({row['ddText']!r}) clips outside dialog: "
                    f"dd=[{row['ddLeft']:.1f}, {row['ddRight']:.1f}] vs dlg=[{dialog_metrics['dlgLeft']:.1f}, {dialog_metrics['dlgRight']:.1f}]"
                )

        if screenshot_dir:
            # Scroll dialog so row 6 (P / N or [ / ]) is clearly visible in narrow viewports
            page.evaluate(
                """() => {
                    const rows = document.querySelectorAll('#shortcuts-dialog .shortcut-row');
                    if (rows[6]) {
                        rows[6].scrollIntoView({ block: 'center', behavior: 'instant' });
                    }
                }"""
            )
            wait_for_layout(page)
            page.screenshot(path=str(screenshot_dir / f"{prefix}{name}-shortcuts-dialog.png"))
    finally:
        context.close()


def check_hadith4_scenario(browser, url: str, scenario: dict, screenshot_dir: Path | None, prefix: str, failures: list[str], page_errors: list[str]):
    name = f"hadith-4-{scenario['name']}"
    width = scenario["width"]
    height = scenario["height"]
    font_size_pct = scenario.get("font_size_pct")

    context = browser.new_context(
        viewport={"width": width, "height": height},
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.on("pageerror", lambda err: page_errors.append(f"[{name}] {err}"))
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())

    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector(".segment-card")
        page.wait_for_selector(".dorar-links a")

        if font_size_pct is not None:
            page.add_style_tag(content=f"html {{ font-size: {font_size_pct}% !important; }}")
            wait_for_layout(page)

        metrics = page.evaluate(
            """() => {
                const innerWidth = window.innerWidth;
                const docScrollWidth = document.documentElement.scrollWidth;
                const section = document.querySelector('.dorar-section');
                const sectionRect = section ? section.getBoundingClientRect() : null;
                const links = Array.from(document.querySelectorAll('.dorar-links a')).map((el, idx) => {
                    const r = el.getBoundingClientRect();
                    const cs = getComputedStyle(el);
                    return {
                        idx,
                        text: (el.textContent || '').trim(),
                        href: el.getAttribute('href') || '',
                        target: el.getAttribute('target') || '',
                        rel: el.getAttribute('rel') || '',
                        left: r.left,
                        right: r.right,
                        width: r.width,
                        overflowWrap: cs.overflowWrap,
                    };
                });
                return {
                    innerWidth,
                    docScrollWidth,
                    sectionLeft: sectionRect ? sectionRect.left : 0,
                    sectionRight: sectionRect ? sectionRect.right : innerWidth,
                    links,
                };
            }"""
        )

        if metrics["docScrollWidth"] > metrics["innerWidth"] + 0.5:
            failures.append(
                f"[{name}] page horizontal overflow on /hadith-4/: "
                f"scrollWidth={metrics['docScrollWidth']} > innerWidth={metrics['innerWidth']}"
            )

        actual_labels = [link["text"] for link in metrics["links"]]
        if actual_labels != EXPECTED_DORAR_LINK_LABELS:
            failures.append(
                f"[{name}] expected .dorar-links a labels {EXPECTED_DORAR_LINK_LABELS!r}, got {actual_labels!r}"
            )

        for link in metrics["links"]:
            if "dorar.net/" in link["text"].lower():
                failures.append(
                    f"[{name}] .dorar-links a[{link['idx']}] still renders raw URL text: {link['text']!r}"
                )
            if link["left"] < -0.5 or link["right"] > metrics["innerWidth"] + 0.5:
                failures.append(
                    f"[{name}] .dorar-links a[{link['idx']}] ({link['text']!r}) clips outside [0, {metrics['innerWidth']}]: "
                    f"left={link['left']:.1f}, right={link['right']:.1f}"
                )
            if link["left"] < metrics["sectionLeft"] - 0.5 or link["right"] > metrics["sectionRight"] + 0.5:
                failures.append(
                    f"[{name}] .dorar-links a[{link['idx']}] ({link['text']!r}) overflows .dorar-section "
                    f"[{metrics['sectionLeft']:.1f}, {metrics['sectionRight']:.1f}]: "
                    f"left={link['left']:.1f}, right={link['right']:.1f}"
                )

        if screenshot_dir:
            page.evaluate(
                """() => {
                    const header = document.querySelector('.dorar-header');
                    if (header) {
                        header.scrollIntoView({ block: 'center', behavior: 'instant' });
                    }
                }"""
            )
            wait_for_layout(page)
            page.screenshot(path=str(screenshot_dir / f"{prefix}{name}-dorar-links.png"))
    finally:
        context.close()


def run_checks(screenshot_dir: Path | None, prefix: str) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    hadith4_url = f"http://127.0.0.1:{port}/hadith-4/"
    failures: list[str] = []
    page_errors: list[str] = []

    if screenshot_dir:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

    scenarios = [
        {"name": "390x844-200pct", "width": 390, "height": 844, "font_size_pct": 200},
        {"name": "390x844-100pct", "width": 390, "height": 844, "font_size_pct": None},
        {"name": "320x256-400zoom", "width": 320, "height": 256, "font_size_pct": None},
        {"name": "1280x800-desktop", "width": 1280, "height": 800, "font_size_pct": None},
    ]

    hadith4_scenarios = [
        {"name": "390x844-200pct", "width": 390, "height": 844, "font_size_pct": 200},
        {"name": "375x667-200pct", "width": 375, "height": 667, "font_size_pct": 200},
        {"name": "320x568-200pct", "width": 320, "height": 568, "font_size_pct": 200},
        {"name": "1280x800-200pct", "width": 1280, "height": 800, "font_size_pct": 200},
    ]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                for sc in scenarios:
                    check_scenario(browser, url, sc, screenshot_dir, prefix, failures, page_errors)
                for sc in hadith4_scenarios:
                    check_hadith4_scenario(browser, hadith4_url, sc, screenshot_dir, prefix, failures, page_errors)
            finally:
                browser.close()
    finally:
        httpd.shutdown()

    if page_errors:
        for err in page_errors:
            failures.append(f"Uncaught pageerror: {err}")

    if failures:
        print(f"FAILED ({len(failures)} issues):")
        for f in failures:
            print(f"  - {f}")
        return 1

    print(
        f"PASSED: Verified all {EXPECTED_ARABIC_NOTES} Arabic .visual-note badges and "
        f"{EXPECTED_SHORTCUT_ROWS} #shortcuts-dialog rows across {len(scenarios)} index.html scenarios, "
        f"plus /hadith-4/ .dorar-links wrapping and descriptive labels across {len(hadith4_scenarios)} "
        "200% text-resize scenarios with zero clipping and zero horizontal overflow."
    )
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Verify visual note and shortcut dialog wrapping under 200% text resize and responsive viewports."
    )
    parser.add_argument("--screenshot-dir", type=Path, default=None)
    parser.add_argument("--prefix", type=str, default="")
    args = parser.parse_args()
    sys.exit(run_checks(args.screenshot_dir, args.prefix))


if __name__ == "__main__":
    main()
