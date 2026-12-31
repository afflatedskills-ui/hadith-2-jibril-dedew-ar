#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 1.4.1 (Use of Color) and SC 1.4.11
(Non-text Contrast) on shared CSS state tokens, non-color geometry cues,
zero-shift active segment cards, focus rings, and Forced Colors rules.

Usage:
  python3 tests/verify_state_tokens_forced_colors.py
  python3 tests/verify_state_tokens_forced_colors.py --screenshots-dir /tmp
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


def check_theme_controls(page, theme: str, screenshots_dir: Path | None) -> tuple[dict, list[str]]:
    failures = []
    page.emulate_media(forced_colors="none", color_scheme=theme)
    page.evaluate(
        """(theme) => {
          document.documentElement.setAttribute('data-theme', theme);
        }""",
        theme,
    )
    page.wait_for_timeout(160)

    data = page.evaluate(
        """() => {
          const readToggle = (el) => {
            const prev = el.getAttribute('aria-pressed');
            el.style.transition = 'none';

            el.setAttribute('aria-pressed', 'false');
            void el.offsetWidth;
            const offStyle = getComputedStyle(el);
            const off = {
              bg: offStyle.backgroundColor,
              fg: offStyle.color,
              borderTopWidth: offStyle.borderTopWidth,
              beforeContent: getComputedStyle(el, '::before').content,
            };

            el.setAttribute('aria-pressed', 'true');
            void el.offsetWidth;
            const onStyle = getComputedStyle(el);
            const on = {
              bg: onStyle.backgroundColor,
              fg: onStyle.color,
              borderTopWidth: onStyle.borderTopWidth,
              borderRightWidth: onStyle.borderRightWidth,
              borderBottomWidth: onStyle.borderBottomWidth,
              borderLeftWidth: onStyle.borderLeftWidth,
              beforeContent: getComputedStyle(el, '::before').content,
            };

            if (prev === null) el.removeAttribute('aria-pressed');
            else el.setAttribute('aria-pressed', prev);
            void el.offsetWidth;
            el.style.transition = '';

            return {
              id: el.id || '',
              className: el.className,
              text: el.textContent.trim(),
              off,
              on,
            };
          };

          const chips = Array.from(document.querySelectorAll('.chip[aria-pressed]')).map(readToggle);
          const loopBtns = Array.from(document.querySelectorAll('.segment-loop-btn')).map(readToggle);
          const dockBtns = Array.from(document.querySelectorAll('.dock-action-btn')).map(readToggle);

          // Active vs inactive chunk pill
          const pills = Array.from(document.querySelectorAll('.chunk-pill'));
          const activePill = pills.find((p) => p.classList.contains('is-active')) || pills[0];
          const inactivePill = pills.find((p) => !p.classList.contains('is-active')) || pills[1];
          const activePillStyle = getComputedStyle(activePill);
          const inactivePillStyle = getComputedStyle(inactivePill);

          // Active segment card geometry
          const activeCard = document.querySelector('.segment-card.is-active') || document.querySelector('.segment-card');
          const cardStyle = getComputedStyle(activeCard);

          // Play button border in standard theme
          const playBtn = document.querySelector('.play-btn');
          const playStyle = getComputedStyle(playBtn);

          // Surface colors for focus contrast checks
          const stickyBg = getComputedStyle(document.querySelector('.sticky-controls')).backgroundColor;
          const cardBg = getComputedStyle(activeCard).backgroundColor;
          const dockBg = getComputedStyle(document.querySelector('.player-dock')).backgroundColor;

          // Shared CSS custom properties
          const rootStyle = getComputedStyle(document.documentElement);
          const tokens = {
            stateActiveBg: rootStyle.getPropertyValue('--state-active-bg').trim(),
            stateActiveFg: rootStyle.getPropertyValue('--state-active-fg').trim(),
            stateActiveBorder: rootStyle.getPropertyValue('--state-active-border').trim(),
            stateBorderWidthActive: rootStyle.getPropertyValue('--state-border-width-active').trim(),
            cardAccentWidth: rootStyle.getPropertyValue('--card-accent-width').trim(),
          };

          return {
            tokens,
            chips,
            loopBtns,
            dockBtns,
            chunkPill: {
              offBg: inactivePillStyle.backgroundColor,
              onBg: activePillStyle.backgroundColor,
              onFg: activePillStyle.color,
              borderWidths: [
                activePillStyle.borderTopWidth,
                activePillStyle.borderRightWidth,
                activePillStyle.borderBottomWidth,
                activePillStyle.borderLeftWidth,
              ],
              boxShadow: activePillStyle.boxShadow,
            },
            activeCard: {
              borderTopWidth: cardStyle.borderTopWidth,
              borderRightWidth: cardStyle.borderRightWidth,
              borderBottomWidth: cardStyle.borderBottomWidth,
              borderInlineStartWidth: cardStyle.borderInlineStartWidth,
              borderInlineStartColor: cardStyle.borderInlineStartColor,
              boxShadow: cardStyle.boxShadow,
            },
            playBtn: {
              borderTopWidth: playStyle.borderTopWidth,
              borderTopStyle: playStyle.borderTopStyle,
              borderTopColor: playStyle.borderTopColor,
            },
            surfaces: { stickyBg, cardBg, dockBg },
          };
        }"""
    )

    # Check shared tokens exist
    for k, v in data["tokens"].items():
        if not v:
            failures.append(f"[{theme}] Missing CSS custom property {k}")

    # Check all toggle controls
    all_toggles = (
        [("chip", c, 5.0) for c in data["chips"]]
        + [("segment-loop-btn", b, 5.0) for b in data["loopBtns"]]
        + [("dock-action-btn", d, 3.0) for d in data["dockBtns"]]
    )

    min_off_on_ratio = 999.0
    min_fg_bg_ratio = 999.0

    for kind, item, required_off_on in all_toggles:
        off_on = contrast_ratio(item["on"]["bg"], item["off"]["bg"])
        fg_bg = contrast_ratio(item["on"]["fg"], item["on"]["bg"])
        min_off_on_ratio = min(min_off_on_ratio, off_on)
        min_fg_bg_ratio = min(min_fg_bg_ratio, fg_bg)
        label = f"{kind}({item['id'] or item['text']})"

        if off_on < required_off_on:
            failures.append(
                f"[{theme}] {label} OFF-to-ON bg contrast {off_on:.2f}:1 < {required_off_on:.1f}:1"
            )
        if fg_bg < 4.5:
            failures.append(f"[{theme}] {label} ON fg-to-bg contrast {fg_bg:.2f}:1 < 4.5:1")
        if "✓" not in item["on"]["beforeContent"]:
            failures.append(
                f"[{theme}] {label} missing ::before checkmark, got {item['on']['beforeContent']!r}"
            )
        for side in ("borderTopWidth", "borderRightWidth", "borderBottomWidth", "borderLeftWidth"):
            if item["on"][side] != "2px":
                failures.append(f"[{theme}] {label} expected 2px {side}, got {item['on'][side]}")

    # Check chunk-pill.is-active
    cp = data["chunkPill"]
    cp_off_on = contrast_ratio(cp["onBg"], cp["offBg"])
    cp_fg_bg = contrast_ratio(cp["onFg"], cp["onBg"])
    if cp_off_on < 5.0:
        failures.append(f"[{theme}] .chunk-pill.is-active OFF-to-ON contrast {cp_off_on:.2f}:1 < 5.0:1")
    if cp_fg_bg < 4.5:
        failures.append(f"[{theme}] .chunk-pill.is-active text contrast {cp_fg_bg:.2f}:1 < 4.5:1")
    if cp["borderWidths"] != ["2px", "2px", "2px", "2px"]:
        failures.append(f"[{theme}] .chunk-pill.is-active expected 2px border, got {cp['borderWidths']}")
    if "inset" not in cp["boxShadow"] or "-3px" not in cp["boxShadow"]:
        failures.append(f"[{theme}] .chunk-pill.is-active missing 3px inset bottom bar, got {cp['boxShadow']!r}")

    # Check segment-card.is-active
    ac = data["activeCard"]
    if ac["borderTopWidth"] != "2px" or ac["borderRightWidth"] != "2px" or ac["borderBottomWidth"] != "2px":
        failures.append(f"[{theme}] .segment-card.is-active expected 2px border, got {ac}")
    if ac["borderInlineStartWidth"] != "4px":
        failures.append(
            f"[{theme}] .segment-card.is-active expected 4px border-inline-start, got {ac['borderInlineStartWidth']}"
        )
    card_border_contrast = contrast_ratio(ac["borderInlineStartColor"], data["surfaces"]["cardBg"])
    if card_border_contrast < 3.0:
        failures.append(
            f"[{theme}] .segment-card.is-active border contrast {card_border_contrast:.2f}:1 < 3.0:1"
        )

    # Check play-btn standard border
    pb = data["playBtn"]
    if pb["borderTopWidth"] != "2px" or pb["borderTopStyle"] != "solid":
        failures.append(f"[{theme}] .play-btn expected 2px solid transparent border, got {pb}")

    # Check keyboard focus ring visibility & contrast on inactive and active controls
    page.keyboard.press("Tab")
    for selector, surface_key in (
        ("#toggle-notes", "stickyBg"),
        ("#toggle-autoscroll", "stickyBg"),
        ("#btn-play-pause", "dockBg"),
    ):
        page.locator(selector).focus()
        # Trigger keyboard focus-visible via Tab/Shift+Tab if needed
        focus_info = page.evaluate(
            """(sel) => {
              const el = document.querySelector(sel);
              const s = getComputedStyle(el);
              return {
                matchesFocusVisible: el.matches(':focus-visible'),
                outlineWidth: s.outlineWidth,
                outlineStyle: s.outlineStyle,
                outlineColor: s.outlineColor,
                outlineOffset: s.outlineOffset,
              };
            }""",
            selector,
        )
        if focus_info["matchesFocusVisible"]:
            if focus_info["outlineWidth"] != "3px" or focus_info["outlineStyle"] != "solid" or focus_info["outlineOffset"] != "2px":
                failures.append(f"[{theme}] {selector}:focus-visible unexpected outline: {focus_info}")
            fc_ratio = contrast_ratio(focus_info["outlineColor"], data["surfaces"][surface_key])
            if fc_ratio < 3.0:
                failures.append(f"[{theme}] {selector}:focus-visible outline contrast {fc_ratio:.2f}:1 < 3.0:1")

    if screenshots_dir is not None:
        # Set up realistic active states matching the approved Stitch design mockup
        page.evaluate(
            """() => {
              document.getElementById('toggle-autoscroll')?.setAttribute('aria-pressed', 'true');
              document.getElementById('toggle-loop')?.setAttribute('aria-pressed', 'true');
              const firstLoop = document.querySelector('.segment-card .segment-loop-btn');
              if (firstLoop) firstLoop.setAttribute('aria-pressed', 'true');
              window.scrollTo(0, 0);
            }"""
        )
        page.wait_for_timeout(160)
        page.screenshot(path=str(screenshots_dir / f"state_tokens_{theme}_desktop.png"), full_page=False)
        # Restore state
        page.evaluate(
            """() => {
              document.getElementById('toggle-loop')?.setAttribute('aria-pressed', 'false');
              const firstLoop = document.querySelector('.segment-card .segment-loop-btn');
              if (firstLoop) firstLoop.setAttribute('aria-pressed', 'false');
            }"""
        )

    summary = {
        "theme": theme,
        "toggleCounts": {
            "chips": len(data["chips"]),
            "segmentLoopBtns": len(data["loopBtns"]),
            "dockActionBtns": len(data["dockBtns"]),
        },
        "minToggleOffOnContrast": round(min_off_on_ratio, 2),
        "minToggleFgBgContrast": round(min_fg_bg_ratio, 2),
        "chunkPillOffOnContrast": round(cp_off_on, 2),
        "activeCardBorderContrast": round(card_border_contrast, 2),
    }
    return summary, failures


def check_card_layout_shift(browser, url: str, width: int, height: int, screenshots_dir: Path | None) -> tuple[dict, list[str]]:
    failures = []
    context = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce")
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
    page.goto(url, wait_until="networkidle")
    page.wait_for_selector(".segment-card")
    page.wait_for_timeout(100)

    shift = page.evaluate(
        """() => {
          const card = document.querySelectorAll('.segment-card')[1];
          const header = card.querySelector('.segment-header');
          const arabic = card.querySelector('.arabic-block');
          const measure = () => ({
            card: card.getBoundingClientRect(),
            header: header.getBoundingClientRect(),
            arabic: arabic.getBoundingClientRect(),
          });
          card.classList.remove('is-active');
          void card.offsetWidth;
          const before = measure();

          card.classList.add('is-active');
          void card.offsetWidth;
          const after = measure();
          card.classList.remove('is-active');

          const maxDelta = (a, b) => Math.max(
            Math.abs(a.left - b.left),
            Math.abs(a.right - b.right),
            Math.abs(a.top - b.top),
            Math.abs(a.width - b.width),
            Math.abs(a.height - b.height),
          );
          return {
            cardDelta: maxDelta(before.card, after.card),
            headerDelta: maxDelta(before.header, after.header),
            arabicDelta: maxDelta(before.arabic, after.arabic),
          };
        }"""
    )

    max_shift = max(shift["cardDelta"], shift["headerDelta"], shift["arabicDelta"])
    if max_shift > 0.5:
        failures.append(f"[{width}x{height}] .segment-card.is-active layout shift detected: {shift}")

    if screenshots_dir is not None and width == 375:
        page.evaluate(
            """() => {
              document.getElementById('toggle-autoscroll')?.setAttribute('aria-pressed', 'true');
              document.getElementById('toggle-loop')?.setAttribute('aria-pressed', 'true');
              const firstLoop = document.querySelector('.segment-card .segment-loop-btn');
              if (firstLoop) firstLoop.setAttribute('aria-pressed', 'true');
              window.scrollTo(0, 0);
            }"""
        )
        page.wait_for_timeout(160)
        page.screenshot(path=str(screenshots_dir / "state_tokens_light_mobile.png"), full_page=False)

    context.close()
    return {
        "viewport": f"{width}x{height}",
        "maxShiftPx": round(max_shift, 3),
        "details": {k: round(v, 3) for k, v in shift.items()},
    }, failures


def check_forced_colors_mode(page, color_scheme: str, screenshots_dir: Path | None) -> tuple[dict, list[str]]:
    failures = []
    page.emulate_media(forced_colors="active", color_scheme=color_scheme)
    page.evaluate(
        """() => {
          document.getElementById('toggle-autoscroll')?.setAttribute('aria-pressed', 'true');
          document.getElementById('toggle-loop')?.setAttribute('aria-pressed', 'true');
          document.getElementById('toggle-loop-range')?.setAttribute('aria-pressed', 'true');
          const firstLoop = document.querySelector('.segment-card .segment-loop-btn');
          if (firstLoop) firstLoop.setAttribute('aria-pressed', 'true');
          const activePlay = document.querySelector('.segment-card.is-active .segment-play-btn');
          if (activePlay) activePlay.setAttribute('aria-pressed', 'false');
          window.scrollTo(0, 0);
        }"""
    )
    page.wait_for_timeout(160)

    # Trigger keyboard focus-visible on a chip
    page.keyboard.press("Tab")
    page.locator("#toggle-notes").focus()

    fc = page.evaluate(
        """() => {
          const probe = document.createElement('span');
          probe.style.forcedColorAdjust = 'none';
          probe.style.backgroundColor = 'Highlight';
          probe.style.color = 'HighlightText';
          probe.style.border = '2px solid ButtonText';
          document.body.appendChild(probe);
          const ps = getComputedStyle(probe);
          const expected = {
            highlight: ps.backgroundColor,
            highlightText: ps.color,
            buttonText: ps.borderTopColor,
          };
          probe.remove();

          const read = (el) => {
            const s = getComputedStyle(el);
            return {
              bg: s.backgroundColor,
              fg: s.color,
              borderTopWidth: s.borderTopWidth,
              borderTopStyle: s.borderTopStyle,
              borderTopColor: s.borderTopColor,
              borderInlineStartWidth: s.borderInlineStartWidth,
              borderInlineStartColor: s.borderInlineStartColor,
              forcedColorAdjust: s.forcedColorAdjust,
              boxShadow: s.boxShadow,
              outlineColor: s.outlineColor,
              outlineWidth: s.outlineWidth,
              outlineOffset: s.outlineOffset,
              matchesFocusVisible: el.matches(':focus-visible'),
            };
          };

          const activePlayBtn = document.querySelector('.segment-card.is-active .segment-play-btn');
          const prevPressed = activePlayBtn.getAttribute('aria-pressed');
          activePlayBtn.setAttribute('aria-pressed', 'false');
          void activePlayBtn.offsetWidth;
          const segmentPlayActive = read(activePlayBtn);

          activePlayBtn.setAttribute('aria-pressed', 'true');
          void activePlayBtn.offsetWidth;
          const segmentPlayActivePlaying = read(activePlayBtn);

          const focusedEl = read(document.getElementById('toggle-notes'));

          activePlayBtn.focus({ preventScroll: true });
          void activePlayBtn.offsetWidth;
          const segmentPlayActivePlayingFocused = read(activePlayBtn);

          // Restore focus to #toggle-notes for consistent screenshot framing while keeping playing state visible
          document.getElementById('toggle-notes')?.focus({ preventScroll: true });

          return {
            matchesMedia: window.matchMedia('(forced-colors: active)').matches,
            expected,
            prevPressed,
            chipPressed: read(document.getElementById('toggle-autoscroll')),
            loopBtnPressed: read(document.querySelector('.segment-card .segment-loop-btn')),
            dockBtnPressed: read(document.getElementById('toggle-loop-range')),
            chunkPillActive: read(document.querySelector('.chunk-pill.is-active')),
            segmentPlayActive,
            segmentPlayActivePlaying,
            segmentPlayActivePlayingFocused,
            segmentCardActive: read(document.querySelector('.segment-card.is-active')),
            playBtn: read(document.querySelector('.play-btn')),
            focusedEl,
          };
        }"""
    )

    if not fc["matchesMedia"]:
        failures.append(f"[forced-colors:{color_scheme}] (forced-colors: active) did not match")

    exp = fc["expected"]
    for key in (
        "chipPressed",
        "loopBtnPressed",
        "dockBtnPressed",
        "chunkPillActive",
        "segmentPlayActive",
        "segmentPlayActivePlaying",
    ):
        item = fc[key]
        if item["bg"] != exp["highlight"]:
            failures.append(
                f"[forced-colors:{color_scheme}] {key} bg {item['bg']} != Highlight ({exp['highlight']})"
            )
        if item["borderTopColor"] != exp["highlight"]:
            failures.append(
                f"[forced-colors:{color_scheme}] {key} borderTopColor {item['borderTopColor']} != Highlight ({exp['highlight']})"
            )
        if item["fg"] != exp["highlightText"]:
            failures.append(
                f"[forced-colors:{color_scheme}] {key} fg {item['fg']} != HighlightText ({exp['highlightText']})"
            )
        if item["forcedColorAdjust"] != "none":
            failures.append(
                f"[forced-colors:{color_scheme}] {key} expected forced-color-adjust: none, got {item['forcedColorAdjust']}"
            )
        if item["boxShadow"] != "none":
            failures.append(
                f"[forced-colors:{color_scheme}] {key} expected box-shadow: none, got {item['boxShadow']}"
            )

    playing_btn = fc["segmentPlayActivePlaying"]
    if playing_btn["borderTopWidth"] != "2px":
        failures.append(
            f"[forced-colors:{color_scheme}] segmentPlayActivePlaying expected 2px borderTopWidth, got {playing_btn['borderTopWidth']}"
        )

    playing_focused = fc["segmentPlayActivePlayingFocused"]
    if playing_focused["matchesFocusVisible"] and (
        playing_focused["outlineWidth"] != "3px"
        or playing_focused["outlineColor"] != exp["highlight"]
        or playing_focused["outlineOffset"] != "2px"
    ):
        failures.append(
            f"[forced-colors:{color_scheme}] segmentPlayActivePlaying:focus-visible expected 3px Highlight outline (offset 2px), got {playing_focused}"
        )

    card = fc["segmentCardActive"]
    if card["borderInlineStartWidth"] != "4px" or card["borderInlineStartColor"] != exp["highlight"]:
        failures.append(
            f"[forced-colors:{color_scheme}] .segment-card.is-active expected 4px Highlight start border, got {card}"
        )
    if card["forcedColorAdjust"] == "none":
        failures.append(
            f"[forced-colors:{color_scheme}] .segment-card.is-active must NOT use forced-color-adjust: none"
        )

    play = fc["playBtn"]
    if play["borderTopWidth"] != "2px" or play["borderTopStyle"] != "solid" or play["borderTopColor"] != exp["buttonText"]:
        failures.append(
            f"[forced-colors:{color_scheme}] .play-btn expected 2px solid ButtonText border, got {play}"
        )
    if play["forcedColorAdjust"] == "none":
        failures.append(f"[forced-colors:{color_scheme}] .play-btn must NOT use forced-color-adjust: none")

    focused = fc["focusedEl"]
    if focused["matchesFocusVisible"] and (focused["outlineWidth"] != "3px" or focused["outlineColor"] != exp["highlight"]):
        failures.append(
            f"[forced-colors:{color_scheme}] :focus-visible expected 3px Highlight outline, got {focused}"
        )

    if screenshots_dir is not None:
        page.screenshot(
            path=str(screenshots_dir / f"state_tokens_forced_colors_{color_scheme}.png"),
            full_page=False,
        )

    # Restore active play button pressed state
    page.evaluate(
        """(prev) => {
          const activePlay = document.querySelector('.segment-card.is-active .segment-play-btn');
          if (!activePlay) return;
          if (prev === null) activePlay.removeAttribute('aria-pressed');
          else activePlay.setAttribute('aria-pressed', prev);
        }""",
        fc["prevPressed"],
    )

    return {"colorScheme": color_scheme, "expected": exp}, failures


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    results = {"themes": [], "layoutShift": [], "forcedColors": []}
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
            page.wait_for_selector(".segment-loop-btn")
            page.wait_for_timeout(120)

            for theme in ("light", "dark"):
                summary, theme_failures = check_theme_controls(page, theme, screenshots_dir)
                results["themes"].append(summary)
                failures.extend(theme_failures)

            for scheme in ("light", "dark"):
                fc_summary, fc_failures = check_forced_colors_mode(page, scheme, screenshots_dir)
                results["forcedColors"].append(fc_summary)
                failures.extend(fc_failures)

            context.close()

            for w, h in ((1280, 800), (375, 812)):
                shift_summary, shift_failures = check_card_layout_shift(browser, url, w, h, screenshots_dir)
                results["layoutShift"].append(shift_summary)
                failures.extend(shift_failures)

            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("STATE_TOKENS_FORCED_COLORS_SUMMARY=" + json.dumps(results, indent=2))
    if failures:
        print("STATE_TOKENS_FORCED_COLORS_FAILURES:")
        for f in failures:
            print("  -", f)
        return 1

    print("ALL_STATE_TOKENS_FORCED_COLORS_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots-dir", type=str, default=None)
    args = parser.parse_args()
    screenshots_dir = Path(args.screenshots_dir) if args.screenshots_dir else None
    sys.exit(run_suite(screenshots_dir=screenshots_dir))


if __name__ == "__main__":
    main()
