#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 3.2.3 Consistent Navigation (Level AA),
G61 / F66, SC 1.4.1 Use of Color (Level A), SC 2.4.7 Focus Visible, SC 2.5.8 Target Size,
SC 2.3.3 Reduced Motion, and Forced Colors support across `/` and `/hadith-4/`.

Usage:
  python3 tests/verify_hadith_switcher_consistency.py
  python3 tests/verify_hadith_switcher_consistency.py --screenshots-dir /tmp/hadith-switcher-screenshots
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

EXPECTED_NAV_LABELS = ["Switch hadith", "Jump to timestamp chunk"]
EXPECTED_PILL_TEXTS = ["Hadith 2 · Hadith Jibril", "Hadith 4 · Matn Only"]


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


def check_page(browser, base_url: str, page_cfg: dict, screenshots_dir: Path | None) -> tuple[dict, list[str]]:
    name = page_cfg["name"]
    url = base_url + page_cfg["path"]
    failures = []

    context = browser.new_context(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
    page.goto(url, wait_until="networkidle")
    page.wait_for_selector(".chunk-pill")
    page.wait_for_timeout(100)

    # 1. Landmarks & header links consistency
    structure = page.evaluate(
        """() => {
          const navs = Array.from(document.querySelectorAll('nav')).map((n) => ({
            ariaLabel: n.getAttribute('aria-label'),
            className: n.className,
            lang: n.getAttribute('lang'),
          }));
          const headerLinks = Array.from(document.querySelectorAll('header a')).map((a) => ({
            text: a.textContent.trim(),
            href: a.getAttribute('href'),
            ariaCurrent: a.getAttribute('aria-current'),
            className: a.className,
            id: a.id || null,
          }));
          const subtitleHadith4Link = document.querySelector('.subtitle #hadith-4-link');
          return {
            navs,
            headerLinks,
            hasSubtitleHadith4Link: Boolean(subtitleHadith4Link),
          };
        }"""
    )

    nav_labels = [n["ariaLabel"] for n in structure["navs"]]
    if nav_labels != EXPECTED_NAV_LABELS:
        failures.append(f"[{name}] Expected <nav> landmarks {EXPECTED_NAV_LABELS}, got {nav_labels}")
    if not structure["navs"] or structure["navs"][0]["lang"] != "en":
        failures.append(f"[{name}] First <nav class='hadith-switcher'> must have lang='en', got {structure['navs'][:1]}")

    first_two = structure["headerLinks"][:2]
    first_two_texts = [a["text"] for a in first_two]
    if first_two_texts != EXPECTED_PILL_TEXTS:
        failures.append(f"[{name}] Expected header links[0..1]={EXPECTED_PILL_TEXTS}, got {first_two_texts}")

    expected_hrefs = page_cfg["expectedHrefs"]
    actual_hrefs = [a["href"] for a in first_two]
    if actual_hrefs != expected_hrefs:
        failures.append(f"[{name}] Expected switcher hrefs {expected_hrefs}, got {actual_hrefs}")

    expected_currents = page_cfg["expectedCurrents"]
    actual_currents = [a["ariaCurrent"] for a in first_two]
    if actual_currents != expected_currents:
        failures.append(f"[{name}] Expected switcher aria-current={expected_currents}, got {actual_currents}")

    if structure["hasSubtitleHadith4Link"]:
        failures.append(f"[{name}] .subtitle must not contain redundant #hadith-4-link")

    # 2. Target size (desktop fine pointer >= 32px)
    desktop_heights = page.evaluate(
        """() => Array.from(document.querySelectorAll('.hadith-nav-pill')).map((el) => el.getBoundingClientRect().height)"""
    )
    if any(h < 32.0 - 0.1 for h in desktop_heights):
        failures.append(f"[{name}] Desktop .hadith-nav-pill height < 32px: {desktop_heights}")

    # 3. Focus-visible outline via keyboard Tab
    page.evaluate("() => { if (document.activeElement) document.activeElement.blur(); }")
    page.keyboard.press("Tab")  # skip link
    page.keyboard.press("Tab")  # first hadith pill
    focus_info = page.evaluate(
        """() => {
          const el = document.activeElement;
          const s = getComputedStyle(el);
          return {
            text: el ? el.textContent.trim() : null,
            className: el ? el.className : null,
            outlineStyle: s.outlineStyle,
            outlineWidth: s.outlineWidth,
            outlineOffset: s.outlineOffset,
          };
        }"""
    )
    if focus_info["text"] != EXPECTED_PILL_TEXTS[0]:
        failures.append(f"[{name}] Expected first header Tab stop to be {EXPECTED_PILL_TEXTS[0]!r}, got {focus_info}")
    if focus_info["outlineStyle"] == "none" or float(focus_info["outlineWidth"].replace("px", "")) < 2.0:
        failures.append(f"[{name}] .hadith-nav-pill missing visible focus outline: {focus_info}")

    page.evaluate("() => { if (document.activeElement) document.activeElement.blur(); }")

    # 4. Light and dark theme contrast + non-color active indicator + hover contrast
    theme_summaries = {}
    for theme in ("light", "dark"):
        page.emulate_media(forced_colors="none", color_scheme=theme)
        page.evaluate("(t) => document.documentElement.setAttribute('data-theme', t)", theme)
        page.wait_for_timeout(100)

        styles = page.evaluate(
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
              const active = document.querySelector('.hadith-nav-pill[aria-current="page"]');
              const inactive = document.querySelector('.hadith-nav-pill:not([aria-current="page"])');
              const headerBg = getComputedStyle(document.querySelector('.site-header')).backgroundColor;
              return { active: read(active), inactive: read(inactive), headerBg };
            }"""
        )

        if styles["active"]["borderWidths"] != ["2px", "2px", "2px", "2px"]:
            failures.append(f"[{name} {theme}] Active pill expected 2px border, got {styles['active']['borderWidths']}")
        if "inset" not in styles["active"]["boxShadow"] or "-3px" not in styles["active"]["boxShadow"]:
            failures.append(f"[{name} {theme}] Active pill missing 3px inset bottom bar, got {styles['active']['boxShadow']!r}")

        fg_bg = contrast_ratio(styles["active"]["fg"], styles["active"]["bg"])
        border_surface = contrast_ratio(styles["active"]["borderColor"], styles["headerBg"])
        if fg_bg < 4.5:
            failures.append(f"[{name} {theme}] Active pill fg/bg contrast {fg_bg:.2f}:1 < 4.5:1")
        if border_surface < 3.0:
            failures.append(f"[{name} {theme}] Active pill border/surface contrast {border_surface:.2f}:1 < 3.0:1")

        # Hover active pill
        active_pill = page.locator('.hadith-nav-pill[aria-current="page"]')
        active_pill.hover()
        page.wait_for_timeout(50)
        hover_style = active_pill.evaluate(
            "el => ({ fg: getComputedStyle(el).color, bg: getComputedStyle(el).backgroundColor })"
        )
        hover_contrast = contrast_ratio(hover_style["fg"], hover_style["bg"])
        if hover_contrast < 4.5:
            failures.append(f"[{name} {theme}] Hovered active pill contrast {hover_contrast:.2f}:1 < 4.5:1")
        page.mouse.move(0, 0)

        theme_summaries[theme] = {
            "fgBg": round(fg_bg, 2),
            "borderSurface": round(border_surface, 2),
            "hoverFgBg": round(hover_contrast, 2),
        }

        if screenshots_dir is not None:
            page.evaluate("() => window.scrollTo(0, 0)")
            page.wait_for_timeout(60)
            if name == "home" and theme == "light":
                page.screenshot(path=str(screenshots_dir / "home_desktop_light.png"))
            page.locator(".site-header").screenshot(path=str(screenshots_dir / f"{name}_header_{theme}.png"))

    # 5. Reduced motion checks
    page.emulate_media(forced_colors="none", reduced_motion="reduce")
    page.wait_for_timeout(60)
    reduced_dur = page.evaluate("() => getComputedStyle(document.querySelector('.hadith-nav-pill')).transitionDuration")
    if parse_max_duration_seconds(reduced_dur) != 0.0:
        failures.append(f"[{name}] Under reduced motion expected 0s transitionDuration, got {reduced_dur!r}")

    page.emulate_media(forced_colors="none", reduced_motion="no-preference")
    page.wait_for_timeout(60)
    default_dur = page.evaluate("() => getComputedStyle(document.querySelector('.hadith-nav-pill')).transitionDuration")
    if abs(parse_max_duration_seconds(default_dur) - 0.14) > 1e-4:
        failures.append(f"[{name}] Under no-preference expected 0.14s transitionDuration, got {default_dur!r}")

    # 6. Forced colors checks
    page.emulate_media(forced_colors="active", color_scheme="light", reduced_motion="reduce")
    page.wait_for_timeout(100)
    fc = page.evaluate(
        """() => {
          const probe = document.createElement('span');
          probe.style.forcedColorAdjust = 'none';
          probe.style.backgroundColor = 'Highlight';
          probe.style.color = 'HighlightText';
          probe.style.border = '2px solid Highlight';
          document.body.appendChild(probe);
          const ps = getComputedStyle(probe);
          const expected = { bg: ps.backgroundColor, fg: ps.color, border: ps.borderTopColor };
          probe.remove();

          const active = getComputedStyle(document.querySelector('.hadith-nav-pill[aria-current="page"]'));
          return {
            expected,
            active: {
              forcedColorAdjust: active.forcedColorAdjust,
              bg: active.backgroundColor,
              fg: active.color,
              border: active.borderTopColor,
              borderWidth: active.borderTopWidth,
            },
          };
        }"""
    )
    if (
        fc["active"]["forcedColorAdjust"] != "none"
        or fc["active"]["bg"] != fc["expected"]["bg"]
        or fc["active"]["fg"] != fc["expected"]["fg"]
        or fc["active"]["border"] != fc["expected"]["border"]
        or fc["active"]["borderWidth"] != "2px"
    ):
        failures.append(f"[{name}] Forced-colors active pill mismatch: {fc}")

    if screenshots_dir is not None:
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_timeout(60)
        page.locator(".site-header").screenshot(path=str(screenshots_dir / f"{name}_header_forced_colors.png"))

    context.close()

    # 7. Coarse pointer / touch target size >= 44px
    touch_context = browser.new_context(
        viewport={"width": 390, "height": 844},
        has_touch=True,
        is_mobile=True,
        reduced_motion="reduce",
    )
    touch_page = touch_context.new_page()
    touch_page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    touch_page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
    touch_page.goto(url, wait_until="networkidle")
    touch_page.wait_for_selector(".hadith-nav-pill")
    touch_heights = touch_page.evaluate(
        """() => Array.from(document.querySelectorAll('.hadith-nav-pill')).map((el) => el.getBoundingClientRect().height)"""
    )
    if any(h < 44.0 - 0.1 for h in touch_heights):
        failures.append(f"[{name}] Coarse-pointer .hadith-nav-pill height < 44px: {touch_heights}")
    touch_context.close()

    summary = {
        "page": name,
        "navLabels": nav_labels,
        "headerLinks": first_two_texts,
        "desktopPillHeights": [round(h, 1) for h in desktop_heights],
        "touchPillHeights": [round(h, 1) for h in touch_heights],
        "themes": theme_summaries,
        "reducedMotion": {"reduced": reduced_dur, "default": default_dur},
    }
    return summary, failures


def run_suite(screenshots_dir: Path | None = None) -> int:
    failures = []

    # Static check: hadith-4/hadith-4.css must not duplicate switcher rules
    hadith4_css = (REPO_ROOT / "hadith-4" / "hadith-4.css").read_text(encoding="utf-8")
    if ".hadith-switcher" in hadith4_css or ".hadith-nav-pill" in hadith4_css:
        failures.append("[static] hadith-4/hadith-4.css still contains duplicated .hadith-switcher / .hadith-nav-pill rules")

    httpd, port = start_static_server(REPO_ROOT)
    base_url = f"http://127.0.0.1:{port}"
    summaries = []

    if screenshots_dir is not None:
        screenshots_dir.mkdir(parents=True, exist_ok=True)

    pages = [
        {
            "name": "home",
            "path": "/",
            "expectedHrefs": ["./", "hadith-4/"],
            "expectedCurrents": ["page", None],
        },
        {
            "name": "hadith4",
            "path": "/hadith-4/",
            "expectedHrefs": ["../", "./"],
            "expectedCurrents": [None, "page"],
        },
    ]

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            for cfg in pages:
                summary, page_failures = check_page(browser, base_url, cfg, screenshots_dir)
                summaries.append(summary)
                failures.extend(page_failures)
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("HADITH_SWITCHER_CONSISTENCY_SUMMARY=" + json.dumps(summaries, indent=2))
    if failures:
        print("HADITH_SWITCHER_CONSISTENCY_FAILURES:")
        for f in failures:
            print("  -", f)
        return 1

    print("ALL_HADITH_SWITCHER_CONSISTENCY_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots-dir", type=str, default=None)
    args = parser.parse_args()
    screenshots_dir = Path(args.screenshots_dir) if args.screenshots_dir else None
    sys.exit(run_suite(screenshots_dir=screenshots_dir))


if __name__ == "__main__":
    main()
