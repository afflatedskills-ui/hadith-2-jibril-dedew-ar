#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 2.4.7 Focus Visible (Level AA)
on the `.chunk-strip` (`nav#chunk-nav`) timestamp jump pills.

Verifies across 1280x800, 375x667, 320x568, and 320x256 in both light and dark
themes that:
- All 16 `.chunk-pill` buttons are reachable via forward `Tab` and reverse `Shift+Tab`.
- Every focused `.chunk-pill` preserves the global 5px focus ring (`outline-width: 3px`,
  `outline-offset: 2px`) with at least 5px of unclipped clearance on all four sides
  inside `.chunk-strip` (and any other clipping ancestor), as well as inline clearance
  from viewport edges.
- Horizontal page overflow stays 0px across all tested viewports and themes.
- The first `.chunk-pill` stays aligned with `.controls-toolbar`.

Usage:
  python3 tests/verify_chunk_strip_focus_outline.py
  python3 tests/verify_chunk_strip_focus_outline.py --screenshots-dir /tmp/chunk-strip-screenshots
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

VIEWPORTS = [
    (1280, 800),
    (375, 667),
    (320, 568),
    (320, 256),
]

THEMES = ("light", "dark")
EXPECTED_PILL_COUNT = 16
REQUIRED_CLEARANCE_PX = 5.0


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


def inspect_active_pill(page) -> dict:
    return page.evaluate(
        """() => {
          const el = document.activeElement;
          const strip = document.getElementById('chunk-nav');
          const toolbar = document.querySelector('.controls-toolbar');
          const pills = Array.from(strip.querySelectorAll('.chunk-pill'));
          const pillIndex = pills.indexOf(el);

          const style = el ? getComputedStyle(el) : null;
          const outlineStyle = style ? style.outlineStyle : 'none';
          const outlineWidth = style ? parseFloat(style.outlineWidth) || 0 : 0;
          const outlineOffset = style ? parseFloat(style.outlineOffset) || 0 : 0;

          const elRect = el ? el.getBoundingClientRect() : null;
          const stripStyle = getComputedStyle(strip);
          const stripRect = strip.getBoundingClientRect();
          const toolbarRect = toolbar.getBoundingClientRect();

          // Collect all clipping ancestors (overflow != visible) using exact scrollport box
          const clippingAncestors = [];
          let cur = el ? el.parentElement : null;
          while (cur && cur !== document.documentElement) {
            const cs = getComputedStyle(cur);
            const clipsX = cs.overflowX !== 'visible';
            const clipsY = cs.overflowY !== 'visible';
            if (clipsX || clipsY) {
              const r = cur.getBoundingClientRect();
              const clipLeft = r.left + cur.clientLeft;
              const clipTop = r.top + cur.clientTop;
              const clipRight = clipLeft + cur.clientWidth;
              const clipBottom = clipTop + cur.clientHeight;
              clippingAncestors.push({
                id: cur.id || cur.className || cur.tagName,
                clipsX,
                clipsY,
                overflowX: cs.overflowX,
                overflowY: cs.overflowY,
                clearLeft: elRect ? elRect.left - clipLeft : null,
                clearRight: elRect ? clipRight - elRect.right : null,
                clearTop: elRect ? elRect.top - clipTop : null,
                clearBottom: elRect ? clipBottom - elRect.bottom : null,
              });
            }
            cur = cur.parentElement;
          }

          return {
            isChunkPill: pillIndex !== -1,
            pillIndex,
            pillCount: pills.length,
            text: el ? el.textContent.trim() : '',
            matchesFocusVisible: Boolean(el && el.matches(':focus-visible')),
            outlineStyle,
            outlineWidth,
            outlineOffset,
            requiredClearance: outlineWidth + outlineOffset,
            elRect: elRect
              ? {
                  left: elRect.left,
                  right: elRect.right,
                  top: elRect.top,
                  bottom: elRect.bottom,
                  width: elRect.width,
                  height: elRect.height,
                }
              : null,
            viewportClearance: elRect
              ? {
                  left: elRect.left,
                  right: window.innerWidth - elRect.right,
                  top: elRect.top,
                  bottom: window.innerHeight - elRect.bottom,
                }
              : null,
            clippingAncestors,
            stripOverflowX: stripStyle.overflowX,
            stripOverflowY: stripStyle.overflowY,
            stripPaddingTop: parseFloat(stripStyle.paddingTop) || 0,
            stripPaddingBottom: parseFloat(stripStyle.paddingBottom) || 0,
            stripPaddingLeft: parseFloat(stripStyle.paddingLeft) || 0,
            stripPaddingRight: parseFloat(stripStyle.paddingRight) || 0,
            stripMarginLeft: parseFloat(stripStyle.marginLeft) || 0,
            stripMarginRight: parseFloat(stripStyle.marginRight) || 0,
            stripScrollLeft: strip.scrollLeft,
            stripScrollWidth: strip.scrollWidth,
            stripClientWidth: strip.clientWidth,
            stripRectLeft: stripRect.left,
            toolbarRectLeft: toolbarRect.left,
            docOverflowPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
          };
        }"""
    )


def verify_case(browser, url: str, width: int, height: int, theme: str, screenshots_dir: Path | None):
    failures = []
    label = f"{width}x{height}/{theme}"

    context = browser.new_context(
        viewport={"width": width, "height": height},
        color_scheme=theme,
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector(".chunk-pill")
    page.wait_for_selector(".segment-card")
    page.wait_for_timeout(120)

    # Verify baseline horizontal page overflow and pill count
    baseline = page.evaluate(
        """() => {
          const strip = document.getElementById('chunk-nav');
          const toolbar = document.querySelector('.controls-toolbar');
          const pills = Array.from(strip.querySelectorAll('.chunk-pill'));
          const firstPillRect = pills[0] ? pills[0].getBoundingClientRect() : null;
          const toolbarRect = toolbar.getBoundingClientRect();
          return {
            pillCount: pills.length,
            docOverflowPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
            firstPillLeft: firstPillRect ? firstPillRect.left : null,
            toolbarLeft: toolbarRect.left,
          };
        }"""
    )
    if baseline["pillCount"] != EXPECTED_PILL_COUNT:
        failures.append(f"[{label}] expected {EXPECTED_PILL_COUNT} chunk pills, found {baseline['pillCount']}")
    if baseline["docOverflowPx"] > 0.5:
        failures.append(f"[{label}] horizontal page overflow: {baseline['docOverflowPx']:.1f}px")
    if baseline["firstPillLeft"] is not None:
        align_delta = abs(baseline["firstPillLeft"] - baseline["toolbarLeft"])
        if align_delta > 1.0:
            failures.append(
                f"[{label}] first pill left ({baseline['firstPillLeft']:.1f}) misaligned with toolbar left ({baseline['toolbarLeft']:.1f})"
            )

    min_clearances = {"top": float("inf"), "bottom": float("inf"), "left": float("inf"), "right": float("inf")}
    max_doc_overflow = baseline["docOverflowPx"]

    def check_focused_pill(direction: str, expected_idx: int):
        nonlocal max_doc_overflow
        st = inspect_active_pill(page)
        max_doc_overflow = max(max_doc_overflow, st["docOverflowPx"])

        if not st["isChunkPill"] or st["pillIndex"] != expected_idx:
            failures.append(
                f"[{label} {direction}] expected pill #{expected_idx + 1}, got isChunkPill={st['isChunkPill']} idx={st['pillIndex']}"
            )
            return st

        if not st["matchesFocusVisible"] or st["outlineStyle"] == "none":
            failures.append(f"[{label} {direction} pill {expected_idx + 1}] :focus-visible outline not active")
        if st["requiredClearance"] < REQUIRED_CLEARANCE_PX:
            failures.append(
                f"[{label} {direction} pill {expected_idx + 1}] expected >= {REQUIRED_CLEARANCE_PX}px focus ring, "
                f"got width={st['outlineWidth']} offset={st['outlineOffset']}"
            )
        if st["docOverflowPx"] > 0.5:
            failures.append(
                f"[{label} {direction} pill {expected_idx + 1}] horizontal page overflow: {st['docOverflowPx']:.1f}px"
            )

        required = max(REQUIRED_CLEARANCE_PX, st["requiredClearance"])

        # Check all clipping ancestors (notably #chunk-nav when overflow-x: auto)
        for anc in st["clippingAncestors"]:
            if anc["clipsY"]:
                min_clearances["top"] = min(min_clearances["top"], anc["clearTop"])
                min_clearances["bottom"] = min(min_clearances["bottom"], anc["clearBottom"])
                if anc["clearTop"] < required - 0.1:
                    failures.append(
                        f"[{label} {direction} pill {expected_idx + 1}] top focus ring clipped by {anc['id']}: "
                        f"clearance={anc['clearTop']:.2f}px < {required:.1f}px"
                    )
                if anc["clearBottom"] < required - 0.1:
                    failures.append(
                        f"[{label} {direction} pill {expected_idx + 1}] bottom focus ring clipped by {anc['id']}: "
                        f"clearance={anc['clearBottom']:.2f}px < {required:.1f}px"
                    )
            if anc["clipsX"]:
                min_clearances["left"] = min(min_clearances["left"], anc["clearLeft"])
                min_clearances["right"] = min(min_clearances["right"], anc["clearRight"])
                if anc["clearLeft"] < required - 0.1:
                    failures.append(
                        f"[{label} {direction} pill {expected_idx + 1}] left focus ring clipped by {anc['id']}: "
                        f"clearance={anc['clearLeft']:.2f}px < {required:.1f}px"
                    )
                if anc["clearRight"] < required - 0.1:
                    failures.append(
                        f"[{label} {direction} pill {expected_idx + 1}] right focus ring clipped by {anc['id']}: "
                        f"clearance={anc['clearRight']:.2f}px < {required:.1f}px"
                    )

        # Always verify viewport inline clearance (even when #chunk-nav has overflow-x: visible at 320x256)
        vp = st["viewportClearance"]
        if vp is not None:
            min_clearances["left"] = min(min_clearances["left"], vp["left"])
            min_clearances["right"] = min(min_clearances["right"], vp["right"])
            if vp["left"] < required - 0.1:
                failures.append(
                    f"[{label} {direction} pill {expected_idx + 1}] left focus ring clipped by viewport: "
                    f"clearance={vp['left']:.2f}px < {required:.1f}px"
                )
            if vp["right"] < required - 0.1:
                failures.append(
                    f"[{label} {direction} pill {expected_idx + 1}] right focus ring clipped by viewport: "
                    f"clearance={vp['right']:.2f}px < {required:.1f}px"
                )

            # When not wrapped inside a short viewport, also ensure vertical viewport clearance
            if not st["clippingAncestors"]:
                # On short viewports (<= 34em), .chunk-strip wraps with overflow: visible;
                # verify #chunk-nav itself does not clip.
                if st["stripOverflowX"] != "visible" or st["stripOverflowY"] != "visible":
                    failures.append(
                        f"[{label} {direction} pill {expected_idx + 1}] expected visible overflow on short viewport, "
                        f"got x={st['stripOverflowX']} y={st['stripOverflowY']}"
                    )

        return st

    # --- Forward Tab pass across all 16 pills ---
    page.locator("#btn-shortcuts").focus()
    for i in range(EXPECTED_PILL_COUNT):
        page.keyboard.press("Tab")
        st = check_focused_pill("Tab", i)
        if screenshots_dir is not None:
            # Capture representative screenshots showing unclipped focus outlines
            if width == 1280 and i == 0:
                page.screenshot(path=str(screenshots_dir / f"chunk-strip-focus-{width}x{height}-{theme}-pill1.png"))
            elif width == 375 and i == EXPECTED_PILL_COUNT - 1:
                page.screenshot(path=str(screenshots_dir / f"chunk-strip-focus-{width}x{height}-{theme}-pill16.png"))
            elif width == 320 and height == 568 and theme == "light" and i == 0:
                page.screenshot(path=str(screenshots_dir / f"chunk-strip-focus-{width}x{height}-{theme}-pill1.png"))
            elif width == 320 and height == 256 and theme == "light" and i == 0:
                page.screenshot(path=str(screenshots_dir / f"chunk-strip-focus-{width}x{height}-{theme}-pill1.png"))

    # Move one step past the last pill, then traverse all 16 pills in reverse with Shift+Tab
    page.keyboard.press("Tab")
    for i in range(EXPECTED_PILL_COUNT - 1, -1, -1):
        page.keyboard.press("Shift+Tab")
        check_focused_pill("Shift+Tab", i)

    summary = {
        "case": label,
        "pillsCheckedForward": EXPECTED_PILL_COUNT,
        "pillsCheckedReverse": EXPECTED_PILL_COUNT,
        "maxDocOverflowPx": round(max_doc_overflow, 2),
        "minClearancePx": {
            k: round(v, 2) if v != float("inf") else None for k, v in min_clearances.items()
        },
    }

    context.close()
    return summary, failures


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    all_summaries = []
    all_failures = []

    if screenshots_dir is not None:
        screenshots_dir.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox"],
            )
            try:
                for width, height in VIEWPORTS:
                    for theme in THEMES:
                        summary, failures = verify_case(browser, url, width, height, theme, screenshots_dir)
                        all_summaries.append(summary)
                        all_failures.extend(failures)
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("CHUNK_STRIP_FOCUS_SUMMARY=" + json.dumps(all_summaries, indent=2))
    if all_failures:
        print(f"CHUNK_STRIP_FOCUS_FAILURES ({len(all_failures)}):")
        for f in all_failures:
            print("  -", f)
        return 1

    print("ALL_CHUNK_STRIP_FOCUS_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Verify .chunk-strip focus outline clearance across desktop/mobile viewports and themes."
    )
    parser.add_argument("--screenshots-dir", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(run_suite(screenshots_dir=args.screenshots_dir))


if __name__ == "__main__":
    main()
