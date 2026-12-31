#!/usr/bin/env python3
"""
Playwright regression check for shared semantic active-state cues
([aria-current="page"] and [aria-selected="true"]) and Forced Colors support
on /hadith-4/ (WCAG 2.2 SC 1.4.1 Use of Color, SC 1.4.11 Non-text Contrast,
and SC 2.3.3 Animation from Interactions / C39).

Usage:
  python3 tests/verify_hadith4_active_states.py
  python3 tests/verify_hadith4_active_states.py --screenshots-dir /tmp
"""

import argparse
import functools
import http.server
import json
import re
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent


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


def parse_rgb(color_str: str) -> tuple[int, int, int, float]:
    m = re.match(
        r"rgba?\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)(?:\s*,\s*(\d+(?:\.\d+)?))?\s*\)",
        color_str.strip(),
    )
    if not m:
        raise ValueError(f"Unsupported color string: {color_str!r}")
    r = int(round(float(m.group(1))))
    g = int(round(float(m.group(2))))
    b = int(round(float(m.group(3))))
    a = float(m.group(4)) if m.group(4) is not None else 1.0
    return (r, g, b, a)


def composite_over(fg: tuple[int, int, int, float], bg: tuple[int, int, int, float]) -> tuple[int, int, int]:
    a = fg[3]
    r = round(fg[0] * a + bg[0] * (1.0 - a))
    g = round(fg[1] * a + bg[1] * (1.0 - a))
    b = round(fg[2] * a + bg[2] * (1.0 - a))
    return (r, g, b)


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(c1_str: str, c2_str: str, base_bg_str: str | None = None) -> float:
    c1 = parse_rgb(c1_str)
    c2 = parse_rgb(c2_str)
    base = parse_rgb(base_bg_str) if base_bg_str else (255, 255, 255, 1.0)
    rgb2 = composite_over(c2, base) if c2[3] < 1.0 else c2[:3]
    rgb1 = composite_over(c1, (*rgb2, 1.0)) if c1[3] < 1.0 else c1[:3]
    l1 = relative_luminance(rgb1)
    l2 = relative_luminance(rgb2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def parse_max_duration_seconds(duration_str: str) -> float:
    parts = [p.strip() for p in duration_str.split(",") if p.strip()]
    vals = []
    for part in parts:
        if part.endswith("ms"):
            vals.append(float(part[:-2]) / 1000.0)
        elif part.endswith("s"):
            vals.append(float(part[:-1]))
    return max(vals) if vals else 0.0


def check_standard_theme(page, theme: str, screenshots_dir: Path | None) -> tuple[dict, list[str]]:
    failures = []
    page.emulate_media(forced_colors="none", color_scheme=theme)
    page.evaluate(
        """(theme) => {
          document.documentElement.setAttribute('data-theme', theme);
        }""",
        theme,
    )
    page.wait_for_timeout(120)

    data = page.evaluate(
        """() => {
          const read = (el) => {
            const s = getComputedStyle(el);
            return {
              bg: s.backgroundColor,
              fg: s.color,
              borderWidths: [s.borderTopWidth, s.borderRightWidth, s.borderBottomWidth, s.borderLeftWidth],
              borderColor: s.borderTopColor,
              boxShadow: s.boxShadow,
            };
          };

          const navActive = document.querySelector('.hadith-nav-pill[aria-current="page"]');
          const navInactive = document.querySelector('.hadith-nav-pill:not([aria-current="page"])');
          const tabActive = document.querySelector('.riwayah-tab[aria-selected="true"]');
          const tabInactive = document.querySelector('.riwayah-tab[aria-selected="false"]');
          const headerBg = getComputedStyle(document.querySelector('.site-header')).backgroundColor;
          const dorarBg = getComputedStyle(document.querySelector('.dorar-section')).backgroundColor;

          // Core controls still intact on /hadith-4/
          const chipActive = document.querySelector('.chip[aria-pressed="true"]');
          const chunkActive = document.querySelector('.chunk-pill.is-active');

          return {
            navActive: read(navActive),
            navInactive: read(navInactive),
            tabActive: read(tabActive),
            tabInactive: read(tabInactive),
            headerBg,
            dorarBg,
            chipActive: chipActive ? {
              borderWidths: read(chipActive).borderWidths,
              beforeContent: getComputedStyle(chipActive, '::before').content,
            } : null,
            chunkActive: chunkActive ? {
              borderWidths: read(chunkActive).borderWidths,
              boxShadow: read(chunkActive).boxShadow,
            } : null,
          };
        }"""
    )

    for name, active, inactive, surface_bg in (
        (".hadith-nav-pill[aria-current='page']", data["navActive"], data["navInactive"], data["headerBg"]),
        (".riwayah-tab[aria-selected='true']", data["tabActive"], data["tabInactive"], data["dorarBg"]),
    ):
        if active["borderWidths"] != ["2px", "2px", "2px", "2px"]:
            failures.append(f"[{theme}] {name} expected 2px border on all sides, got {active['borderWidths']}")
        if inactive["borderWidths"] != ["1px", "1px", "1px", "1px"]:
            failures.append(f"[{theme}] inactive sibling of {name} expected 1px border, got {inactive['borderWidths']}")
        if "inset" not in active["boxShadow"] or "-3px" not in active["boxShadow"]:
            failures.append(f"[{theme}] {name} missing 3px inset bottom bar, got {active['boxShadow']!r}")
        if inactive["boxShadow"] != "none":
            failures.append(f"[{theme}] inactive sibling of {name} expected no boxShadow, got {inactive['boxShadow']!r}")

        fg_bg = contrast_ratio(active["fg"], active["bg"])
        if fg_bg < 4.5:
            failures.append(f"[{theme}] {name} fg-to-bg contrast {fg_bg:.2f}:1 < 4.5:1")
        bg_diff = contrast_ratio(active["bg"], inactive["bg"])
        if bg_diff < 3.0:
            failures.append(f"[{theme}] {name} active-vs-inactive bg contrast {bg_diff:.2f}:1 < 3.0:1")
        border_surface = contrast_ratio(active["borderColor"], surface_bg)
        if border_surface < 3.0:
            failures.append(f"[{theme}] {name} active border-to-surface contrast {border_surface:.2f}:1 < 3.0:1")

    # Hovering active nav pill must keep active contrast
    active_pill = page.locator('.hadith-nav-pill[aria-current="page"]')
    active_pill.hover()
    page.wait_for_timeout(60)
    hover_style = active_pill.evaluate(
        "el => ({ fg: getComputedStyle(el).color, bg: getComputedStyle(el).backgroundColor })"
    )
    hover_contrast = contrast_ratio(hover_style["fg"], hover_style["bg"])
    if hover_contrast < 4.5:
        failures.append(f"[{theme}] hovered .hadith-nav-pill[aria-current='page'] contrast {hover_contrast:.2f}:1 < 4.5:1")
    page.mouse.move(0, 0)

    # Check core controls on /hadith-4/
    if data["chipActive"]:
        if data["chipActive"]["borderWidths"] != ["2px", "2px", "2px", "2px"] or "✓" not in data["chipActive"]["beforeContent"]:
            failures.append(f"[{theme}] .chip[aria-pressed='true'] regressed on /hadith-4/: {data['chipActive']}")
    if data["chunkActive"]:
        if data["chunkActive"]["borderWidths"] != ["2px", "2px", "2px", "2px"] or "inset" not in data["chunkActive"]["boxShadow"]:
            failures.append(f"[{theme}] .chunk-pill.is-active regressed on /hadith-4/: {data['chunkActive']}")

    if screenshots_dir is not None:
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_timeout(60)
        page.locator(".site-header").screenshot(path=str(screenshots_dir / f"hadith4_nav_{theme}.png"))
        page.evaluate(
            """() => {
              const sec = document.querySelector('.dorar-section');
              const sticky = document.querySelector('.sticky-controls');
              const offset = sticky ? sticky.getBoundingClientRect().height + 16 : 160;
              window.scrollTo(0, sec.getBoundingClientRect().top + window.scrollY - offset);
            }"""
        )
        page.wait_for_timeout(80)
        tabs_box = page.locator(".dorar-section").bounding_box()
        page.screenshot(
            path=str(screenshots_dir / f"hadith4_tabs_{theme}.png"),
            clip={"x": tabs_box["x"], "y": tabs_box["y"], "width": tabs_box["width"], "height": 260},
        )

    summary = {
        "theme": theme,
        "navFgBgContrast": round(contrast_ratio(data["navActive"]["fg"], data["navActive"]["bg"]), 2),
        "navBorderContrast": round(contrast_ratio(data["navActive"]["borderColor"], data["headerBg"]), 2),
        "tabFgBgContrast": round(contrast_ratio(data["tabActive"]["fg"], data["tabActive"]["bg"]), 2),
        "tabBorderContrast": round(contrast_ratio(data["tabActive"]["borderColor"], data["dorarBg"]), 2),
    }
    return summary, failures


def check_forced_colors(page, color_scheme: str, screenshots_dir: Path | None) -> tuple[dict, list[str]]:
    failures = []
    page.emulate_media(forced_colors="active", color_scheme=color_scheme)
    page.wait_for_timeout(120)

    fc = page.evaluate(
        """() => {
          const probe = document.createElement('span');
          probe.style.forcedColorAdjust = 'none';
          probe.style.backgroundColor = 'Highlight';
          probe.style.color = 'HighlightText';
          probe.style.border = '2px solid Highlight';
          document.body.appendChild(probe);
          const ps = getComputedStyle(probe);
          const expected = {
            highlight: ps.backgroundColor,
            highlightText: ps.color,
            highlightBorder: ps.borderTopColor,
          };
          probe.remove();

          const read = (el) => {
            const s = getComputedStyle(el);
            return {
              forcedColorAdjust: s.forcedColorAdjust,
              bg: s.backgroundColor,
              fg: s.color,
              borderColor: s.borderTopColor,
              borderWidths: [s.borderTopWidth, s.borderRightWidth, s.borderBottomWidth, s.borderLeftWidth],
              boxShadow: s.boxShadow,
            };
          };

          return {
            matchesMedia: window.matchMedia('(forced-colors: active)').matches,
            expected,
            navActive: read(document.querySelector('.hadith-nav-pill[aria-current="page"]')),
            navInactive: read(document.querySelector('.hadith-nav-pill:not([aria-current="page"])')),
            tabActive: read(document.querySelector('.riwayah-tab[aria-selected="true"]')),
            tabInactive: read(document.querySelector('.riwayah-tab[aria-selected="false"]')),
          };
        }"""
    )

    if not fc["matchesMedia"]:
        failures.append(f"[forced-colors:{color_scheme}] (forced-colors: active) did not match")

    exp = fc["expected"]
    for name, active, inactive in (
        (".hadith-nav-pill[aria-current='page']", fc["navActive"], fc["navInactive"]),
        (".riwayah-tab[aria-selected='true']", fc["tabActive"], fc["tabInactive"]),
    ):
        if active["forcedColorAdjust"] != "none":
            failures.append(f"[forced-colors:{color_scheme}] {name} expected forced-color-adjust: none, got {active['forcedColorAdjust']}")
        if active["bg"] != exp["highlight"]:
            failures.append(f"[forced-colors:{color_scheme}] {name} bg {active['bg']} != Highlight ({exp['highlight']})")
        if active["borderColor"] != exp["highlightBorder"]:
            failures.append(f"[forced-colors:{color_scheme}] {name} borderColor {active['borderColor']} != Highlight ({exp['highlightBorder']})")
        if active["fg"] != exp["highlightText"]:
            failures.append(f"[forced-colors:{color_scheme}] {name} fg {active['fg']} != HighlightText ({exp['highlightText']})")
        if active["borderWidths"] != ["2px", "2px", "2px", "2px"]:
            failures.append(f"[forced-colors:{color_scheme}] {name} expected 2px border, got {active['borderWidths']}")
        if inactive["forcedColorAdjust"] == "none":
            failures.append(f"[forced-colors:{color_scheme}] inactive sibling of {name} must not set forced-color-adjust: none")
        if inactive["borderWidths"] != ["1px", "1px", "1px", "1px"]:
            failures.append(f"[forced-colors:{color_scheme}] inactive sibling of {name} expected 1px border, got {inactive['borderWidths']}")

    if screenshots_dir is not None:
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_timeout(60)
        page.locator(".site-header").screenshot(path=str(screenshots_dir / f"hadith4_nav_forced_colors_{color_scheme}.png"))
        page.evaluate(
            """() => {
              const sec = document.querySelector('.dorar-section');
              const sticky = document.querySelector('.sticky-controls');
              const offset = sticky ? sticky.getBoundingClientRect().height + 16 : 160;
              window.scrollTo(0, sec.getBoundingClientRect().top + window.scrollY - offset);
            }"""
        )
        page.wait_for_timeout(80)
        tabs_box = page.locator(".dorar-section").bounding_box()
        page.screenshot(
            path=str(screenshots_dir / f"hadith4_tabs_forced_colors_{color_scheme}.png"),
            clip={"x": tabs_box["x"], "y": tabs_box["y"], "width": tabs_box["width"], "height": 260},
        )

    return {"colorScheme": color_scheme, "expected": exp}, failures


def check_tab_layout_shift(browser, url: str, width: int, height: int) -> tuple[dict, list[str]]:
    failures = []
    context = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce")
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
    page.goto(url, wait_until="networkidle")
    page.wait_for_selector(".riwayah-tab")
    page.locator(".riwayah-tabs").scroll_into_view_if_needed()
    page.wait_for_timeout(80)

    def snapshot_rects():
        return page.evaluate(
            """() => {
              const bar = document.querySelector('.riwayah-tabs').getBoundingClientRect();
              const tabs = Array.from(document.querySelectorAll('.riwayah-tab')).map((el) => {
                const r = el.getBoundingClientRect();
                return { id: el.id, left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height };
              });
              return {
                bar: { left: bar.left, right: bar.right, top: bar.top, bottom: bar.bottom, width: bar.width, height: bar.height },
                tabs,
              };
            }"""
        )

    baseline = snapshot_rects()
    max_delta = 0.0
    for tab_id in ("#tab-muslim", "#tab-jami", "#tab-bukhari"):
        page.locator(tab_id).click()
        page.wait_for_timeout(40)
        after = snapshot_rects()
        for prop in ("left", "right", "top", "bottom", "width", "height"):
            max_delta = max(max_delta, abs(baseline["bar"][prop] - after["bar"][prop]))
        for b_tab, a_tab in zip(baseline["tabs"], after["tabs"]):
            for prop in ("left", "right", "top", "bottom", "width", "height"):
                max_delta = max(max_delta, abs(b_tab[prop] - a_tab[prop]))

    if max_delta > 0.1:
        failures.append(f"[{width}x{height}] Tab bar layout shift detected when switching tabs: {max_delta:.3f}px")

    context.close()
    return {"viewport": f"{width}x{height}", "maxTabShiftPx": round(max_delta, 3)}, failures


def check_reduced_motion(page) -> tuple[dict, list[str]]:
    failures = []
    page.emulate_media(forced_colors="none", reduced_motion="reduce")
    page.wait_for_timeout(60)
    reduced_dur = page.evaluate("() => getComputedStyle(document.querySelector('.hadith-nav-pill')).transitionDuration")
    if parse_max_duration_seconds(reduced_dur) != 0.0:
        failures.append(f"[reduced-motion] .hadith-nav-pill expected 0s transitionDuration, got {reduced_dur!r}")

    page.emulate_media(forced_colors="none", reduced_motion="no-preference")
    page.wait_for_timeout(60)
    default_dur = page.evaluate("() => getComputedStyle(document.querySelector('.hadith-nav-pill')).transitionDuration")
    if abs(parse_max_duration_seconds(default_dur) - 0.14) > 1e-4:
        failures.append(f"[no-preference] .hadith-nav-pill expected 0.14s transitionDuration, got {default_dur!r}")

    return {"reducedDuration": reduced_dur, "defaultDuration": default_dur}, failures


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/hadith-4/"
    results = {"themes": [], "forcedColors": [], "tabLayoutShift": [], "reducedMotion": None}
    failures = []

    if screenshots_dir is not None:
        screenshots_dir.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            context = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
            page = context.new_page()
            page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
            page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
            page.goto(url, wait_until="networkidle")
            page.wait_for_selector(".riwayah-tab")
            page.wait_for_timeout(120)

            for theme in ("light", "dark"):
                summary, theme_failures = check_standard_theme(page, theme, screenshots_dir)
                results["themes"].append(summary)
                failures.extend(theme_failures)

            for scheme in ("light", "dark"):
                fc_summary, fc_failures = check_forced_colors(page, scheme, screenshots_dir)
                results["forcedColors"].append(fc_summary)
                failures.extend(fc_failures)

            rm_summary, rm_failures = check_reduced_motion(page)
            results["reducedMotion"] = rm_summary
            failures.extend(rm_failures)

            context.close()

            for w, h in ((1280, 800), (375, 812)):
                shift_summary, shift_failures = check_tab_layout_shift(browser, url, w, h)
                results["tabLayoutShift"].append(shift_summary)
                failures.extend(shift_failures)

            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("HADITH4_ACTIVE_STATES_SUMMARY=" + json.dumps(results, indent=2))
    if failures:
        print("HADITH4_ACTIVE_STATES_FAILURES:")
        for f in failures:
            print("  -", f)
        return 1

    print("ALL_HADITH4_ACTIVE_STATES_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots-dir", type=str, default=None)
    args = parser.parse_args()
    screenshots_dir = Path(args.screenshots_dir) if args.screenshots_dir else None
    sys.exit(run_suite(screenshots_dir=screenshots_dir))


if __name__ == "__main__":
    main()
