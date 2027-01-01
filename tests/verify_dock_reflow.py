#!/usr/bin/env python3
"""
Playwright regression check for player dock reflow and target sizing across viewports.

Usage:
  python3 tests/verify_dock_reflow.py
  python3 tests/verify_dock_reflow.py --screenshot-dir /tmp/dock-screenshots
"""

import argparse
import functools
import http.server
import os
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent

DOCK_BUTTON_IDS = [
    "btn-prev-chunk",
    "btn-back-5",
    "btn-play-pause",
    "btn-fwd-5",
    "btn-next-chunk",
    "toggle-loop-range",
    "btn-speed",
]

VIEWPORT_WIDTHS = [320, 340, 360, 375, 390, 1280]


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


def measure_viewport(page, width: int, height: int, coarse: bool, loop_bar_visible: bool):
    if loop_bar_visible:
        page.evaluate(
            """() => {
                const bar = document.getElementById('loop-bar');
                const repick = document.getElementById('btn-loop-repick');
                const count = document.getElementById('loop-bar-count');
                const text = document.getElementById('loop-bar-text');
                if (bar) bar.hidden = false;
                if (repick) repick.hidden = false;
                if (count) count.hidden = false;
                if (text) text.textContent = 'Looping phrase (Chunk 1)';
                document.body.classList.add('has-loop-bar');
            }"""
        )
    else:
        page.evaluate(
            """() => {
                const bar = document.getElementById('loop-bar');
                if (bar) bar.hidden = true;
                document.body.classList.remove('has-loop-bar');
            }"""
        )

    # Allow ResizeObserver on .player-dock to update chrome offsets
    page.evaluate(
        "() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))"
    )

    return page.evaluate(
        """(buttonIds) => {
            const innerWidth = window.innerWidth;
            const innerHeight = window.innerHeight;
            const scrollWidth = document.documentElement.scrollWidth;
            const pointerCoarse = window.matchMedia('(pointer: coarse)').matches;
            const dock = document.querySelector('.player-dock');
            const dockRect = dock.getBoundingClientRect();
            const bodyPaddingBottom = parseFloat(getComputedStyle(document.body).paddingBottom) || 0;

            const buttons = buttonIds.map((id) => {
                const el = document.getElementById(id);
                const r = el.getBoundingClientRect();
                return {
                    id,
                    left: r.left,
                    right: r.right,
                    top: r.top,
                    bottom: r.bottom,
                    width: r.width,
                    height: r.height,
                };
            });

            const loopBar = document.getElementById('loop-bar');
            let loopActionsRect = null;
            if (loopBar && !loopBar.hidden) {
                const actions = loopBar.querySelector('.loop-bar-actions');
                if (actions) {
                    const r = actions.getBoundingClientRect();
                    loopActionsRect = {
                        left: r.left,
                        right: r.right,
                        width: r.width,
                        height: r.height,
                    };
                }
            }

            return {
                innerWidth,
                innerHeight,
                scrollWidth,
                pointerCoarse,
                dockHeight: dockRect.height,
                dockTop: dockRect.top,
                bodyPaddingBottom,
                buttons,
                loopActionsRect,
            };
        }""",
        DOCK_BUTTON_IDS,
    )


WCAG_TEXT_SPACING_CSS = """
* {
  line-height: 1.5 !important;
  letter-spacing: 0.12em !important;
  word-spacing: 0.16em !important;
}
p {
  margin-bottom: 2em !important;
}
"""

LOOP_STATES = ["pick-start", "pick-end", "quote-loop", "chunk-loop"]


def enter_loop_state(page, state_name: str):
    """Drive the real UI into one of the four loop bar states."""
    page.evaluate(
        """() => {
            const audio = document.getElementById('audio-el');
            if (audio) {
                audio.muted = true;
                audio.pause();
            }
            const bar = document.getElementById('loop-bar');
            const clearBtn = document.getElementById('btn-loop-clear');
            if (bar && !bar.hidden && clearBtn) {
                clearBtn.click();
            }
        }"""
    )

    if state_name == "pick-start":
        page.evaluate("() => document.getElementById('toggle-loop-range').click()")
    elif state_name == "pick-end":
        page.evaluate(
            """() => {
                document.getElementById('toggle-loop-range').click();
                const firstWord = document.querySelector('.word[data-widx="0"]');
                if (!firstWord) throw new Error('Missing first transcript word');
                firstWord.click();
            }"""
        )
    elif state_name == "quote-loop":
        page.evaluate(
            """() => {
                const quoteBtn = document.querySelector('button[aria-label^="Loop Quran or Hadith quote in chunk"]');
                if (!quoteBtn) throw new Error('Missing quote loop button');
                quoteBtn.click();
                const audio = document.getElementById('audio-el');
                if (audio) audio.pause();
            }"""
        )
    elif state_name == "chunk-loop":
        page.evaluate(
            """() => {
                document.getElementById('toggle-loop').click();
                const audio = document.getElementById('audio-el');
                if (audio) audio.pause();
            }"""
        )
    else:
        raise ValueError(f"Unknown loop state: {state_name}")

    # Wait one animation frame for layout/ResizeObserver settling
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")


def measure_loop_bar(page):
    return page.evaluate(
        """() => {
            const doc = document.documentElement;
            const bar = document.getElementById('loop-bar');
            const info = bar.querySelector('.loop-bar-info');
            const text = document.getElementById('loop-bar-text');
            const actions = bar.querySelector('.loop-bar-actions');
            const dock = document.querySelector('.player-dock');

            const barRect = bar.getBoundingClientRect();
            const textRect = text.getBoundingClientRect();
            const actionsRect = actions.getBoundingClientRect();
            const dockRect = dock.getBoundingClientRect();

            const textStyle = getComputedStyle(text);
            const dockStyle = getComputedStyle(dock);
            const bodyStyle = getComputedStyle(document.body);
            const htmlStyle = getComputedStyle(doc);

            const rootFontSize = parseFloat(htmlStyle.fontSize) || 16;
            const visibleBtns = Array.from(actions.querySelectorAll('.loop-bar-btn'))
                .filter((b) => !b.hidden)
                .map((b) => {
                    const r = b.getBoundingClientRect();
                    return {
                        id: b.id,
                        left: r.left,
                        right: r.right,
                        width: r.width,
                        height: r.height,
                    };
                });

            return {
                innerWidth: window.innerWidth,
                docScrollWidth: doc.scrollWidth,
                barHidden: bar.hidden,
                barScrollWidth: bar.scrollWidth,
                barClientWidth: bar.clientWidth,
                barLeft: barRect.left,
                barRight: barRect.right,
                barHeight: barRect.height,
                infoWidth: info.getBoundingClientRect().width,
                textContent: (text.textContent || '').trim(),
                textWidth: textRect.width,
                textHeight: textRect.height,
                textScrollWidth: text.scrollWidth,
                textClientWidth: text.clientWidth,
                textWhiteSpace: textStyle.whiteSpace,
                textOverflow: textStyle.overflow,
                actionsLeft: actionsRect.left,
                actionsRight: actionsRect.right,
                visibleBtns,
                dockPosition: dockStyle.position,
                dockHeight: dockRect.height,
                rootFontSize,
                bodyPaddingBottom: parseFloat(bodyStyle.paddingBottom) || 0,
                scrollPaddingBottom: parseFloat(htmlStyle.scrollPaddingBottom) || 0,
            };
        }"""
    )


def run_loop_bar_checks(browser, url: str, screenshot_dir: Path | None, prefix: str, failures: list[str]):
    scenarios = [
        {"name": "390x844-default", "width": 390, "height": 844, "coarse": True, "font_size": None, "text_spacing": False},
        {"name": "390x844-text-spacing", "width": 390, "height": 844, "coarse": True, "font_size": None, "text_spacing": True},
        {"name": "390x844-200pct-text", "width": 390, "height": 844, "coarse": False, "font_size": 32, "text_spacing": False},
        {"name": "320x256-reflow", "width": 320, "height": 256, "coarse": False, "font_size": None, "text_spacing": False},
        {"name": "1280x800-desktop", "width": 1280, "height": 800, "coarse": False, "font_size": None, "text_spacing": False},
    ]

    checked = 0
    for sc in scenarios:
        context = browser.new_context(
            viewport={"width": sc["width"], "height": sc["height"]},
            has_touch=sc["coarse"],
            is_mobile=sc["coarse"],
            reduced_motion="reduce",
        )
        page = context.new_page()
        page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
        page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
        if sc["font_size"] is not None:
            cdp = context.new_cdp_session(page)
            cdp.send("Page.setFontSizes", {"fontSizes": {"standard": sc["font_size"]}})

        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_selector(".segment-card")
        page.wait_for_selector(".word[data-widx='0']")
        if sc["text_spacing"]:
            page.add_style_tag(content=WCAG_TEXT_SPACING_CSS)
            page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")

        min_btn_height = 38.0 if sc["coarse"] else 28.0

        for state_name in LOOP_STATES:
            checked += 1
            case_name = f"loop-bar/{sc['name']}/{state_name}"
            enter_loop_state(page, state_name)
            m = measure_loop_bar(page)

            if m["barHidden"]:
                failures.append(f"[{case_name}] #loop-bar is unexpectedly hidden")
                continue

            if not m["textContent"]:
                failures.append(f"[{case_name}] #loop-bar-text is empty")

            if m["textWidth"] <= 0 or m["textHeight"] <= 0:
                failures.append(
                    f"[{case_name}] #loop-bar-text has non-positive dimensions "
                    f"({m['textWidth']:.1f}x{m['textHeight']:.1f}px)"
                )

            if m["textScrollWidth"] > m["textClientWidth"] + 1.0:
                failures.append(
                    f"[{case_name}] #loop-bar-text clips horizontally: "
                    f"scrollWidth={m['textScrollWidth']} > clientWidth={m['textClientWidth']} "
                    f"(text={m['textContent']!r})"
                )

            if m["textWhiteSpace"] != "normal" or m["textOverflow"] != "visible":
                failures.append(
                    f"[{case_name}] expected white-space:normal and overflow:visible, "
                    f"got {m['textWhiteSpace']}/{m['textOverflow']}"
                )

            if m["barScrollWidth"] > m["barClientWidth"] + 1.0:
                failures.append(
                    f"[{case_name}] .loop-bar clips horizontally: "
                    f"scrollWidth={m['barScrollWidth']} > clientWidth={m['barClientWidth']}"
                )

            if m["barLeft"] < -0.5 or m["barRight"] > m["innerWidth"] + 0.5:
                failures.append(
                    f"[{case_name}] .loop-bar outside viewport [0, {m['innerWidth']}]: "
                    f"left={m['barLeft']:.1f}, right={m['barRight']:.1f}"
                )

            if m["docScrollWidth"] > m["innerWidth"] + 0.5:
                failures.append(
                    f"[{case_name}] page horizontal overflow: "
                    f"scrollWidth={m['docScrollWidth']} > innerWidth={m['innerWidth']}"
                )

            if m["actionsLeft"] < -0.5 or m["actionsRight"] > m["innerWidth"] + 0.5:
                failures.append(
                    f"[{case_name}] .loop-bar-actions outside viewport [0, {m['innerWidth']}]: "
                    f"left={m['actionsLeft']:.1f}, right={m['actionsRight']:.1f}"
                )

            for btn in m["visibleBtns"]:
                if btn["left"] < -0.5 or btn["right"] > m["innerWidth"] + 0.5:
                    failures.append(
                        f"[{case_name}] #{btn['id']} outside viewport [0, {m['innerWidth']}]: "
                        f"left={btn['left']:.1f}, right={btn['right']:.1f}"
                    )
                if btn["height"] < min_btn_height - 0.5:
                    failures.append(
                        f"[{case_name}] #{btn['id']} height too small: "
                        f"{btn['height']:.1f}px (min {min_btn_height}px)"
                    )

            expected_dock_h = int(m["dockHeight"] + 0.9999)
            rem = m["rootFontSize"]
            if m["dockPosition"] == "fixed":
                expected_body_pad = expected_dock_h + 1.5 * rem
                expected_scroll_pad = expected_dock_h + 1.0 * rem
                if abs(m["bodyPaddingBottom"] - expected_body_pad) > 1.5:
                    failures.append(
                        f"[{case_name}] body padding-bottom ({m['bodyPaddingBottom']:.1f}px) "
                        f"does not match expected ({expected_body_pad:.1f}px for dock {m['dockHeight']:.1f}px)"
                    )
                if abs(m["scrollPaddingBottom"] - expected_scroll_pad) > 1.5:
                    failures.append(
                        f"[{case_name}] html scroll-padding-bottom ({m['scrollPaddingBottom']:.1f}px) "
                        f"does not match expected ({expected_scroll_pad:.1f}px for dock {m['dockHeight']:.1f}px)"
                    )
                if m["bodyPaddingBottom"] < m["dockHeight"] - 1.0:
                    failures.append(
                        f"[{case_name}] body padding-bottom ({m['bodyPaddingBottom']:.1f}px) "
                        f"< dockHeight ({m['dockHeight']:.1f}px)"
                    )
                if m["scrollPaddingBottom"] < m["dockHeight"] - 1.0:
                    failures.append(
                        f"[{case_name}] html scroll-padding-bottom ({m['scrollPaddingBottom']:.1f}px) "
                        f"< dockHeight ({m['dockHeight']:.1f}px)"
                    )
            else:
                if m["bodyPaddingBottom"] > 0.5:
                    failures.append(
                        f"[{case_name}] unpinned dock should clear body padding-bottom, got {m['bodyPaddingBottom']:.1f}px"
                    )
                if m["scrollPaddingBottom"] > 0.5:
                    failures.append(
                        f"[{case_name}] unpinned dock should clear html scroll-padding-bottom, got {m['scrollPaddingBottom']:.1f}px"
                    )

            if screenshot_dir and state_name == "quote-loop":
                if m["dockPosition"] != "fixed":
                    page.locator(".player-dock").scroll_into_view_if_needed()
                out_file = screenshot_dir / f"{prefix}loop-bar-{sc['name']}-{state_name}.png"
                page.screenshot(path=str(out_file))

        # Verify rapid transitions immediately update computed offsets without stale cached values
        if sc["name"] == "390x844-default":
            rapid_results = page.evaluate(
                """() => {
                    const doc = document.documentElement;
                    const dock = document.querySelector('.player-dock');
                    const audio = document.getElementById('audio-el');
                    if (audio) audio.muted = true;
                    const check = (label) => {
                        const actual = Math.ceil(dock.getBoundingClientRect().height);
                        const htmlStyle = getComputedStyle(doc);
                        const bodyStyle = getComputedStyle(document.body);
                        const rem = parseFloat(htmlStyle.fontSize) || 16;
                        const scrollPad = parseFloat(htmlStyle.scrollPaddingBottom) || 0;
                        const bodyPad = parseFloat(bodyStyle.paddingBottom) || 0;
                        return {
                            label,
                            actual,
                            expectedScrollPad: actual + rem,
                            expectedBodyPad: actual + 1.5 * rem,
                            scrollPad,
                            bodyPad,
                        };
                    };
                    const out = [];
                    document.getElementById('btn-loop-clear').click();
                    out.push(check('cleared'));
                    document.getElementById('toggle-loop-range').click();
                    out.push(check('pick-start'));
                    document.querySelector('.word[data-widx="0"]').click();
                    out.push(check('pick-end'));
                    document.querySelector('button[aria-label^="Loop Quran or Hadith quote in chunk"]').click();
                    if (audio) audio.pause();
                    out.push(check('quote-loop'));
                    document.getElementById('toggle-loop').click();
                    if (audio) audio.pause();
                    out.push(check('chunk-loop'));
                    return out;
                }"""
            )
            for item in rapid_results:
                if abs(item["scrollPad"] - item["expectedScrollPad"]) > 1.5:
                    failures.append(
                        f"[loop-bar/rapid/{item['label']}] stale html scroll-padding-bottom: "
                        f"{item['scrollPad']}px vs expected {item['expectedScrollPad']}px (dock={item['actual']}px)"
                    )
                if abs(item["bodyPad"] - item["expectedBodyPad"]) > 1.5:
                    failures.append(
                        f"[loop-bar/rapid/{item['label']}] stale body padding-bottom: "
                        f"{item['bodyPad']}px vs expected {item['expectedBodyPad']}px (dock={item['actual']}px)"
                    )

        context.close()

    return checked


def run_checks(screenshot_dir: Path | None, prefix: str):
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    failures = []
    loop_checks = 0

    if screenshot_dir:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                for coarse in (False, True):
                    pointer_label = "coarse" if coarse else "fine"
                    min_target = 44.0 if coarse else 24.0

                    for width in VIEWPORT_WIDTHS:
                        height = 667 if width < 1000 else 800
                        context = browser.new_context(
                            viewport={"width": width, "height": height},
                            has_touch=coarse,
                            is_mobile=coarse,
                        )
                        page = context.new_page()
                        # Prevent external font requests from slowing down or failing offline
                        page.route(
                            "**://fonts.googleapis.com/**",
                            lambda route: route.abort(),
                        )
                        page.route(
                            "**://fonts.gstatic.com/**",
                            lambda route: route.abort(),
                        )
                        page.goto(url, wait_until="domcontentloaded")
                        page.wait_for_selector(".player-dock")

                        for loop_bar_visible in (False, True):
                            loop_label = "loop-on" if loop_bar_visible else "loop-off"
                            case_name = f"{width}px/{pointer_label}/{loop_label}"
                            m = measure_viewport(page, width, height, coarse, loop_bar_visible)

                            if m["pointerCoarse"] != coarse:
                                failures.append(
                                    f"[{case_name}] expected pointerCoarse={coarse}, got {m['pointerCoarse']}"
                                )

                            if m["scrollWidth"] > m["innerWidth"] + 0.5:
                                failures.append(
                                    f"[{case_name}] horizontal overflow: scrollWidth={m['scrollWidth']} > innerWidth={m['innerWidth']}"
                                )

                            for btn in m["buttons"]:
                                if btn["left"] < -0.5 or btn["right"] > m["innerWidth"] + 0.5:
                                    clip = max(-btn["left"], btn["right"] - m["innerWidth"])
                                    failures.append(
                                        f"[{case_name}] #{btn['id']} clips outside [0, {m['innerWidth']}] "
                                        f"(left={btn['left']:.1f}, right={btn['right']:.1f}, clip={clip:.1f}px)"
                                    )
                                if btn["width"] < min_target - 0.5 or btn["height"] < min_target - 0.5:
                                    failures.append(
                                        f"[{case_name}] #{btn['id']} target too small: "
                                        f"{btn['width']:.1f}x{btn['height']:.1f}px (min {min_target}px)"
                                    )

                            if loop_bar_visible and m["loopActionsRect"]:
                                lr = m["loopActionsRect"]
                                if lr["left"] < -0.5 or lr["right"] > m["innerWidth"] + 0.5:
                                    failures.append(
                                        f"[{case_name}] .loop-bar-actions clips outside viewport "
                                        f"(left={lr['left']:.1f}, right={lr['right']:.1f})"
                                    )

                            if m["bodyPaddingBottom"] < m["dockHeight"] - 1.0:
                                failures.append(
                                    f"[{case_name}] body padding-bottom ({m['bodyPaddingBottom']:.1f}px) "
                                    f"< dockHeight ({m['dockHeight']:.1f}px)"
                                )

                            if screenshot_dir and width in (320, 375, 1280) and (
                                (not loop_bar_visible) or (width == 320 and coarse)
                            ):
                                out_file = screenshot_dir / f"{prefix}{width}px-{pointer_label}-{loop_label}.png"
                                page.screenshot(path=str(out_file))

                        context.close()

                # Also check 400% zoom viewport (320x256) with fine pointer & loop bar
                context = browser.new_context(viewport={"width": 320, "height": 256})
                page = context.new_page()
                page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
                page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_selector(".player-dock")
                m_zoom = measure_viewport(page, 320, 256, False, False)
                m_zoom_loop = measure_viewport(page, 320, 256, False, True)
                print(
                    f"400% zoom (320x256, fine): dockHeight={m_zoom['dockHeight']:.1f}px "
                    f"(loop-on: {m_zoom_loop['dockHeight']:.1f}px)"
                )
                context.close()

                loop_checks = run_loop_bar_checks(browser, url, screenshot_dir, prefix, failures)
            finally:
                browser.close()
    finally:
        httpd.shutdown()

    if failures:
        print(f"FAILED ({len(failures)} issues):")
        for f in failures:
            print(f"  - {f}")
        return 1

    print(
        f"PASSED: All {len(VIEWPORT_WIDTHS) * 2 * 2} viewport/pointer/loop-bar combinations and "
        f"{loop_checks} loop-bar wrapping/reflow checks have zero horizontal overflow, zero clipping, "
        "valid target sizes, and accurate chrome offsets."
    )
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verify player dock reflow and target sizing.")
    parser.add_argument("--screenshot-dir", type=Path, default=None)
    parser.add_argument("--prefix", type=str, default="")
    args = parser.parse_args()
    sys.exit(run_checks(args.screenshot_dir, args.prefix))


if __name__ == "__main__":
    main()
