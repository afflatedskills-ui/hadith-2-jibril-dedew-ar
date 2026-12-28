#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 1.4.11 (Non-text Contrast),
SC 1.4.1 (Use of Color), and SC 1.4.3 (Contrast Minimum) on Arabic word
highlight and A-B loop state cues across light, dark, and Forced Colors modes,
plus RTL zero-jitter stability when toggling word state classes.

Usage:
  python3 tests/verify_word_highlight_contrast.py
  python3 tests/verify_word_highlight_contrast.py --screenshots-dir /tmp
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


def check_theme(page, theme: str, screenshots_dir: Path | None) -> tuple[dict, list[str]]:
    failures = []
    page.emulate_media(forced_colors="none", color_scheme=theme)
    page.evaluate(
        """(theme) => {
          document.documentElement.setAttribute('data-theme', theme);
        }""",
        theme,
    )
    page.wait_for_timeout(80)

    # Apply loop and active classes, verify zero RTL layout shift, then wait for 80ms CSS transition to finish
    shift_result = page.evaluate(
        """() => {
          const cards = Array.from(document.querySelectorAll('.segment-card'));
          const card1 = cards[0];
          const words1 = Array.from(card1.querySelectorAll('.word'));
          // Clear any existing classes on all words
          document.querySelectorAll('.word').forEach((w) => {
            w.classList.remove('is-loop-range', 'is-loop-start', 'is-loop-end', 'is-active');
          });

          // Snapshot baseline rects for all words in card 1 before applying state classes
          const beforeRects = words1.map((w) => {
            const r = w.getBoundingClientRect();
            return { left: r.left, right: r.right, top: r.top, width: r.width };
          });

          // Apply loop on words 0..4 and active on word 2 (inside loop) and word 6 (outside loop)
          for (let i = 0; i <= 4; i++) words1[i].classList.add('is-loop-range');
          words1[0].classList.add('is-loop-start');
          words1[4].classList.add('is-loop-end');
          words1[2].classList.add('is-active');
          words1[6].classList.add('is-active');

          const afterRects = words1.map((w) => {
            const r = w.getBoundingClientRect();
            return { left: r.left, right: r.right, top: r.top, width: r.width };
          });

          let maxShift = 0;
          for (let i = 0; i < beforeRects.length; i++) {
            maxShift = Math.max(
              maxShift,
              Math.abs(afterRects[i].left - beforeRects[i].left),
              Math.abs(afterRects[i].right - beforeRects[i].right),
              Math.abs(afterRects[i].top - beforeRects[i].top),
              Math.abs(afterRects[i].width - beforeRects[i].width)
            );
          }

          // Remove extra active on word 6 so screenshot matches single active word inside loop
          words1[6].classList.remove('is-active');
          return { maxShift };
        }"""
    )

    # Wait for the 80ms CSS transition on .word (background-color, color) to complete
    page.wait_for_timeout(160)

    metrics = page.evaluate(
        """() => {
          const cards = Array.from(document.querySelectorAll('.segment-card'));
          const card1 = cards[0];
          const words1 = Array.from(card1.querySelectorAll('.word'));
          const quoteWord = document.querySelector('.word.is-quote');
          const quoteMark = document.querySelector('.quote-mark');

          const styleOf = (el) => {
            const s = getComputedStyle(el);
            return {
              color: s.color,
              backgroundColor: s.backgroundColor,
              borderBottomWidth: s.borderBottomWidth,
              borderBottomStyle: s.borderBottomStyle,
              borderBottomColor: s.borderBottomColor,
              textDecorationLine: s.textDecorationLine,
            };
          };

          const cardBg = getComputedStyle(card1).backgroundColor;
          const normalWord = words1[7];
          const loopStart = words1[0];
          const loopInterior = words1[1];
          const activeInLoop = words1[2];
          const loopEnd = words1[4];

          const quoteWordStyle = quoteWord ? styleOf(quoteWord) : null;
          const quoteMarkStyle = quoteMark ? styleOf(quoteMark) : null;

          // Measure quote-mark inside active word (temporarily disable transition for synchronous probe)
          let activeQuoteMarkColor = null;
          if (quoteMark && quoteMark.closest('.word')) {
            const qw = quoteMark.closest('.word');
            qw.style.transition = 'none';
            qw.classList.add('is-active');
            activeQuoteMarkColor = getComputedStyle(quoteMark).color;
            qw.classList.remove('is-active');
            void qw.offsetWidth;
            qw.style.transition = '';
          }

          // Measure combined all-4 classes on single word
          words1[0].style.transition = 'none';
          words1[0].classList.add('is-loop-end', 'is-active');
          const allFourStyle = styleOf(words1[0]);
          words1[0].classList.remove('is-loop-end', 'is-active');
          void words1[0].offsetWidth;
          words1[0].style.transition = '';

          return {
            cardBg,
            normalWord: styleOf(normalWord),
            loopStart: styleOf(loopStart),
            loopInterior: styleOf(loopInterior),
            loopEnd: styleOf(loopEnd),
            activeInLoop: styleOf(activeInLoop),
            allFourStyle,
            quoteWord: quoteWordStyle,
            quoteMark: quoteMarkStyle,
            activeQuoteMarkColor,
          };
        }"""
    )
    metrics["maxShift"] = shift_result["maxShift"]

    card_bg = metrics["cardBg"]
    loop_bg = metrics["loopInterior"]["backgroundColor"]
    active_bg = metrics["activeInLoop"]["backgroundColor"]

    # Non-text contrast checks (>= 3.0)
    ratios = {
        "activeBg_vs_cardBg": contrast_ratio(active_bg, card_bg),
        "activeBg_vs_loopBg": contrast_ratio(active_bg, loop_bg, card_bg),
        "activeBorder_vs_activeBg": contrast_ratio(metrics["activeInLoop"]["borderBottomColor"], active_bg, card_bg),
        "loopBorder_vs_cardBg": contrast_ratio(metrics["loopInterior"]["borderBottomColor"], card_bg),
        "loopBorder_vs_loopBg": contrast_ratio(metrics["loopInterior"]["borderBottomColor"], loop_bg, card_bg),
        # Text contrast checks (>= 4.5)
        "activeText_vs_activeBg": contrast_ratio(metrics["activeInLoop"]["color"], active_bg, card_bg),
        "normalText_vs_cardBg": contrast_ratio(metrics["normalWord"]["color"], card_bg),
        "normalText_vs_loopBg": contrast_ratio(metrics["normalWord"]["color"], loop_bg, card_bg),
    }
    if metrics["quoteWord"]:
        ratios["quoteText_vs_cardBg"] = contrast_ratio(metrics["quoteWord"]["color"], card_bg)
        ratios["quoteText_vs_loopBg"] = contrast_ratio(metrics["quoteWord"]["color"], loop_bg, card_bg)
    if metrics["quoteMark"]:
        ratios["quoteMark_vs_cardBg"] = contrast_ratio(metrics["quoteMark"]["color"], card_bg)
        ratios["quoteMark_vs_loopBg"] = contrast_ratio(metrics["quoteMark"]["color"], loop_bg, card_bg)
    if metrics["activeQuoteMarkColor"]:
        ratios["activeQuoteMark_vs_activeBg"] = contrast_ratio(metrics["activeQuoteMarkColor"], active_bg, card_bg)

    non_text_keys = [
        "activeBg_vs_cardBg",
        "activeBg_vs_loopBg",
        "activeBorder_vs_activeBg",
        "loopBorder_vs_cardBg",
        "loopBorder_vs_loopBg",
    ]
    for k in non_text_keys:
        if ratios[k] < 3.0:
            failures.append(f"[{theme}] {k} = {ratios[k]:.2f}:1 < 3.0:1")

    for k, val in ratios.items():
        if k not in non_text_keys and val < 4.5:
            failures.append(f"[{theme}] {k} = {val:.2f}:1 < 4.5:1")

    # Non-color bottom-border cues
    if metrics["loopInterior"]["borderBottomStyle"] != "dashed" or metrics["loopInterior"]["borderBottomWidth"] != "2px":
        failures.append(
            f"[{theme}] .word.is-loop-range expected 2px dashed border-bottom, got "
            f"{metrics['loopInterior']['borderBottomWidth']} {metrics['loopInterior']['borderBottomStyle']}"
        )
    for label, style in (("is-loop-start", metrics["loopStart"]), ("is-loop-end", metrics["loopEnd"])):
        if style["borderBottomStyle"] != "solid" or style["borderBottomWidth"] != "3px":
            failures.append(
                f"[{theme}] .word.{label} expected 3px solid border-bottom, got "
                f"{style['borderBottomWidth']} {style['borderBottomStyle']}"
            )
        if "underline" in style["textDecorationLine"]:
            failures.append(f"[{theme}] .word.{label} should not use text-decoration: underline")

    if metrics["activeInLoop"]["borderBottomStyle"] != "solid" or metrics["activeInLoop"]["borderBottomWidth"] != "3px":
        failures.append(
            f"[{theme}] .word.is-active expected 3px solid border-bottom, got "
            f"{metrics['activeInLoop']['borderBottomWidth']} {metrics['activeInLoop']['borderBottomStyle']}"
        )

    # Cascade when all 4 classes apply to the same word
    if (
        metrics["allFourStyle"]["backgroundColor"] != active_bg
        or metrics["allFourStyle"]["borderBottomStyle"] != "solid"
        or metrics["allFourStyle"]["borderBottomWidth"] != "3px"
        or metrics["allFourStyle"]["borderBottomColor"] != metrics["activeInLoop"]["borderBottomColor"]
    ):
        failures.append(f"[{theme}] .word.is-active did not cleanly override loop classes when all 4 are present")

    # Zero RTL line-wrap / horizontal shift
    if metrics["maxShift"] > 0.5:
        failures.append(f"[{theme}] RTL layout shift detected when toggling word states: maxShift={metrics['maxShift']:.2f}px")

    if screenshots_dir is not None:
        # Also set A-B button pressed for realistic screenshot
        page.evaluate("() => window.scrollTo(0, 0)")
        page.wait_for_timeout(50)
        shot_path = screenshots_dir / f"word_highlight_{theme}.png"
        page.screenshot(path=str(shot_path), full_page=False)

    return {
        "theme": theme,
        "maxShiftPx": round(metrics["maxShift"], 3),
        "ratios": {k: round(v, 2) for k, v in ratios.items()},
    }, failures


def check_forced_colors(page, screenshots_dir: Path | None) -> tuple[dict, list[str]]:
    failures = []
    page.emulate_media(forced_colors="active", color_scheme="dark")
    page.wait_for_timeout(160)

    fc = page.evaluate(
        """() => {
          const card1 = document.querySelector('.segment-card');
          const words1 = Array.from(card1.querySelectorAll('.word'));
          const probe = document.createElement('span');
          probe.style.forcedColorAdjust = 'none';
          probe.style.backgroundColor = 'Highlight';
          probe.style.color = 'HighlightText';
          probe.style.borderBottom = '2px solid CanvasText';
          document.body.appendChild(probe);
          const probeStyle = getComputedStyle(probe);
          const expected = {
            highlight: probeStyle.backgroundColor,
            highlightText: probeStyle.color,
            canvasText: probeStyle.borderBottomColor,
          };
          probe.remove();

          const styleOf = (el) => {
            const s = getComputedStyle(el);
            return {
              color: s.color,
              backgroundColor: s.backgroundColor,
              borderBottomWidth: s.borderBottomWidth,
              borderBottomStyle: s.borderBottomStyle,
              borderBottomColor: s.borderBottomColor,
            };
          };

          return {
            matchesMedia: window.matchMedia('(forced-colors: active)').matches,
            expected,
            normalWord: styleOf(words1[7]),
            loopStart: styleOf(words1[0]),
            loopInterior: styleOf(words1[1]),
            activeInLoop: styleOf(words1[2]),
            loopEnd: styleOf(words1[4]),
          };
        }"""
    )

    if not fc["matchesMedia"]:
        failures.append("[forced-colors] (forced-colors: active) media query did not match")

    exp = fc["expected"]
    normal = fc["normalWord"]
    if normal["borderBottomStyle"] != "none":
        failures.append(
            f"[forced-colors] resting .word should have no visible bottom border, got {normal}"
        )

    if fc["loopInterior"]["borderBottomStyle"] != "dashed" or fc["loopInterior"]["borderBottomWidth"] != "2px":
        failures.append(f"[forced-colors] .word.is-loop-range border-bottom mismatch: {fc['loopInterior']}")
    if fc["loopInterior"]["borderBottomColor"] != exp["canvasText"]:
        failures.append(
            f"[forced-colors] .word.is-loop-range border color {fc['loopInterior']['borderBottomColor']} != CanvasText ({exp['canvasText']})"
        )

    for label, style in (("is-loop-start", fc["loopStart"]), ("is-loop-end", fc["loopEnd"])):
        if style["borderBottomStyle"] != "solid" or style["borderBottomWidth"] != "3px":
            failures.append(f"[forced-colors] .word.{label} border-bottom mismatch: {style}")
        if style["borderBottomColor"] != exp["canvasText"]:
            failures.append(
                f"[forced-colors] .word.{label} border color {style['borderBottomColor']} != CanvasText ({exp['canvasText']})"
            )

    act = fc["activeInLoop"]
    if act["backgroundColor"] != exp["highlight"]:
        failures.append(
            f"[forced-colors] .word.is-active background {act['backgroundColor']} != Highlight ({exp['highlight']})"
        )
    if act["color"] != exp["highlightText"]:
        failures.append(
            f"[forced-colors] .word.is-active color {act['color']} != HighlightText ({exp['highlightText']})"
        )
    if act["borderBottomStyle"] != "solid" or act["borderBottomWidth"] != "3px" or act["borderBottomColor"] != exp["highlightText"]:
        failures.append(
            f"[forced-colors] .word.is-active border-bottom mismatch: {act} (expected 3px solid {exp['highlightText']})"
        )

    if screenshots_dir is not None:
        shot_path = screenshots_dir / "word_highlight_forced_colors.png"
        page.screenshot(path=str(shot_path), full_page=False)

    return fc, failures


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    all_results = []
    all_failures = []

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
            page.wait_for_selector(".word")
            page.wait_for_timeout(100)

            for theme in ("light", "dark"):
                res, fails = check_theme(page, theme, screenshots_dir)
                all_results.append(res)
                all_failures.extend(fails)

            fc_res, fc_fails = check_forced_colors(page, screenshots_dir)
            all_results.append({"theme": "forced-colors", "details": fc_res})
            all_failures.extend(fc_fails)

            context.close()
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("WORD_HIGHLIGHT_CONTRAST_SUMMARY=" + json.dumps(all_results, indent=2))
    if all_failures:
        print("WORD_HIGHLIGHT_CONTRAST_FAILURES:")
        for f in all_failures:
            print("  -", f)
        return 1

    print("ALL_WORD_HIGHLIGHT_CONTRAST_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots-dir", type=str, default=None)
    args = parser.parse_args()
    screenshots_dir = Path(args.screenshots_dir) if args.screenshots_dir else None
    sys.exit(run_suite(screenshots_dir=screenshots_dir))


if __name__ == "__main__":
    main()
