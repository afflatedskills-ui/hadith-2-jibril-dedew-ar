#!/usr/bin/env python3
"""
Playwright regression check for dynamic chrome unpinning when pinned controls
shrink the visible reading band below 160px (WCAG 2.2 SC 2.4.11 Focus Not
Obscured (Minimum) & Failure F110).

Verifies:
  1. 320x568 coarse with #loop-bar and #player-alert active:
     .sticky-controls unpins to position: static, scroll-padding-top is 0px,
     all 16 segment cards' focused controls are unobstructed, coarse targets
     remain >= 44px, and no horizontal overflow occurs.
  2. 360x640 coarse at 125% root text size (both html.style.fontSize='125%'
     and browser 20px standard font) with #loop-bar and #player-alert active:
     all 16 segment cards' focused controls are unobstructed.
  3. 320x568 fine with #loop-bar and #player-alert active, and 320x568 coarse
     with #loop-bar only: zero focused controls obscured.
  4. When .player-dock alone leaves < 160px of viewport height (even above the
     34em CSS fallback), .player-dock also unpins to position: static with
     scroll-padding-bottom: 0px and body padding-bottom: 0px.
  5. Dismissing #player-alert and clearing #loop-bar restores pinned state
     cleanly where combined height leaves >= 184px, with zero ResizeObserver
     oscillation.
  6. Desktop (1280x800) and taller mobile (390x844) keep both bars pinned.

Usage:
  python3 tests/verify_dynamic_chrome_unpin.py
  python3 tests/verify_dynamic_chrome_unpin.py --screenshots-dir /tmp/unpin-screenshots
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


def settle_layout(page, ms: int = 120):
    page.evaluate("() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
    page.wait_for_timeout(ms)


def open_page(
    browser,
    url: str,
    width: int,
    height: int,
    coarse: bool = False,
    font_size_px: int | None = None,
    root_font_size_css: str | None = None,
    fail_audio: bool = False,
):
    context = browser.new_context(
        viewport={"width": width, "height": height},
        has_touch=coarse,
        is_mobile=coarse,
        reduced_motion="reduce",
    )
    page = context.new_page()
    page.route("**://fonts.googleapis.com/**", lambda route: route.abort())
    page.route("**://fonts.gstatic.com/**", lambda route: route.abort())
    if fail_audio:
        page.route("**/audio/**", lambda route: route.fulfill(status=404, body="Not Found"))
    if font_size_px is not None:
        cdp = context.new_cdp_session(page)
        cdp.send("Page.setFontSizes", {"fontSizes": {"standard": font_size_px}})

    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector(".segment-card")
    page.wait_for_selector(".chunk-pill")
    if root_font_size_css:
        page.evaluate(
            "(sz) => { document.documentElement.style.fontSize = sz; }",
            root_font_size_css,
        )
    settle_layout(page)
    return context, page


def activate_banners(page, loop_bar: bool = True, player_alert: bool = True):
    page.evaluate(
        """() => {
          const audio = document.getElementById('audio-el');
          if (audio) {
            audio.muted = true;
            audio.pause();
          }
        }"""
    )
    if loop_bar:
        # Activate quote loop on Chunk 4 (or first quote loop button)
        page.evaluate(
            """() => {
              const btn = document.querySelector('button[aria-label="Loop Quran or Hadith quote in chunk 4"]')
                || document.querySelector('button[aria-label^="Loop Quran or Hadith quote in chunk"]')
                || document.getElementById('toggle-loop');
              if (!btn) throw new Error('Missing loop trigger button');
              btn.click();
              const audio = document.getElementById('audio-el');
              if (audio) audio.pause();
            }"""
        )
        page.wait_for_function("() => !document.getElementById('loop-bar').hidden", timeout=3000)

    if player_alert:
        # Trigger real audio error alert via play button (when audio is routed to 404)
        page.evaluate(
            """() => {
              const playBtn = document.getElementById('btn-play-pause');
              if (playBtn) playBtn.click();
            }"""
        )
        page.wait_for_function("() => !document.getElementById('player-alert').hidden", timeout=5000)

    settle_layout(page)


def inspect_chrome(page) -> dict:
    return page.evaluate(
        """() => {
          const root = document.documentElement;
          const body = document.body;
          const sticky = document.getElementById('sticky-controls');
          const dock = document.querySelector('.player-dock');
          const chunkStrip = document.getElementById('chunk-nav');
          const loopBar = document.getElementById('loop-bar');
          const playerAlert = document.getElementById('player-alert');

          const rootStyle = getComputedStyle(root);
          const bodyStyle = getComputedStyle(body);
          const stickyStyle = getComputedStyle(sticky);
          const dockStyle = getComputedStyle(dock);
          const chunkStyle = getComputedStyle(chunkStrip);

          const coarseButtons = Array.from(
            document.querySelectorAll('.controls-toolbar .chip, .chunk-pill, .dock-btn, .dock-action-btn')
          ).filter((el) => !el.hidden && !el.closest('[hidden]'));
          const minTargetHeight = coarseButtons.length
            ? Math.min(...coarseButtons.map((el) => el.getBoundingClientRect().height))
            : 0;

          return {
            innerWidth: window.innerWidth,
            innerHeight: window.innerHeight,
            docScrollWidth: root.scrollWidth,
            hasUnpinTop: root.classList.contains('chrome-unpin-top'),
            hasUnpinBottom: root.classList.contains('chrome-unpin-bottom'),
            stickyPosition: stickyStyle.position,
            stickyBoxShadow: stickyStyle.boxShadow,
            stickyHeight: sticky.getBoundingClientRect().height,
            dockPosition: dockStyle.position,
            dockBoxShadow: dockStyle.boxShadow,
            dockHeight: dock.getBoundingClientRect().height,
            chunkStripFlexWrap: chunkStyle.flexWrap,
            scrollPaddingTop: parseFloat(rootStyle.scrollPaddingTop) || 0,
            scrollPaddingBottom: parseFloat(rootStyle.scrollPaddingBottom) || 0,
            bodyPaddingBottom: parseFloat(bodyStyle.paddingBottom) || 0,
            loopBarVisible: Boolean(loopBar && !loopBar.hidden),
            playerAlertVisible: Boolean(playerAlert && !playerAlert.hidden),
            minTargetHeight,
          };
        }"""
    )


def check_segment_card_focus_visibility(page) -> dict:
    """
    Focus the primary control in every .segment-card (all 16 chunks) and verify
    zero overlap with any pinned chrome (.sticky-controls when sticky,
    .player-dock when fixed) and that every focused control is within the viewport.
    """
    return page.evaluate(
        """() => {
          const cards = Array.from(document.querySelectorAll('.segment-card'));
          const sticky = document.getElementById('sticky-controls');
          const dock = document.querySelector('.player-dock');

          const overlapArea = (a, b) => {
            const x = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left));
            const y = Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
            return x * y;
          };

          const isPinned = (el) => {
            if (!el) return false;
            const pos = getComputedStyle(el).position;
            return pos === 'sticky' || pos === 'fixed';
          };

          window.scrollTo(0, 0);
          let cardsChecked = 0;
          let controlsChecked = 0;
          const obscured = [];

          for (let i = 0; i < cards.length; i++) {
            const card = cards[i];
            const controls = Array.from(card.querySelectorAll('a[href], button:not([disabled])')).filter((el) => {
              if (el.hidden || el.closest('[hidden]')) return false;
              const s = getComputedStyle(el);
              return s.display !== 'none' && s.visibility !== 'hidden';
            });
            if (controls.length > 0) cardsChecked++;

            for (const ctrl of controls) {
              ctrl.focus({ preventScroll: false });
              const r = ctrl.getBoundingClientRect();
              const area = r.width * r.height;
              if (area <= 0) continue;
              controlsChecked++;

              const stickyPinned = isPinned(sticky);
              const dockPinned = isPinned(dock);
              const stickyOverlap = stickyPinned ? overlapArea(r, sticky.getBoundingClientRect()) : 0;
              const dockOverlap = dockPinned ? overlapArea(r, dock.getBoundingClientRect()) : 0;
              const outOfViewport = r.top < -1 || r.bottom > window.innerHeight + 1;

              if (stickyOverlap > 0.5 || dockOverlap > 0.5 || outOfViewport) {
                obscured.push({
                  cardIndex: i,
                  className: ctrl.className,
                  ariaLabel: ctrl.getAttribute('aria-label'),
                  top: Math.round(r.top * 10) / 10,
                  bottom: Math.round(r.bottom * 10) / 10,
                  vh: window.innerHeight,
                  stickyOverlap: Math.round(stickyOverlap * 10) / 10,
                  dockOverlap: Math.round(dockOverlap * 10) / 10,
                  outOfViewport,
                });
              }
            }
          }

          return {
            totalCards: cards.length,
            cardsChecked,
            controlsChecked,
            obscuredCount: obscured.length,
            obscured: obscured.slice(0, 5),
          };
        }"""
    )


def run_suite(screenshots_dir: Path | None = None) -> int:
    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"
    failures = []
    results = []

    if screenshots_dir:
        screenshots_dir.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
            )
            try:
                # 1. 320x568 coarse with #loop-bar + #player-alert
                ctx, page = open_page(browser, url, 320, 568, coarse=True, fail_audio=True)
                activate_banners(page, loop_bar=True, player_alert=True)
                chrome = inspect_chrome(page)
                focus = check_segment_card_focus_visibility(page)
                results.append({"case": "320x568/coarse/loop+alert", "chrome": chrome, "focus": focus})

                if chrome["stickyPosition"] != "static":
                    failures.append(f"[320x568/coarse/loop+alert] expected sticky static, got {chrome['stickyPosition']}")
                if not chrome["hasUnpinTop"]:
                    failures.append("[320x568/coarse/loop+alert] expected chrome-unpin-top class on <html>")
                if chrome["scrollPaddingTop"] != 0:
                    failures.append(f"[320x568/coarse/loop+alert] expected scroll-padding-top 0, got {chrome['scrollPaddingTop']}")
                if chrome["chunkStripFlexWrap"] != "wrap":
                    failures.append(f"[320x568/coarse/loop+alert] expected .chunk-strip wrap, got {chrome['chunkStripFlexWrap']}")
                if chrome["docScrollWidth"] > chrome["innerWidth"] + 0.5:
                    failures.append(f"[320x568/coarse/loop+alert] horizontal overflow {chrome['docScrollWidth']} > {chrome['innerWidth']}")
                if chrome["minTargetHeight"] < 43.5:
                    failures.append(f"[320x568/coarse/loop+alert] coarse target height {chrome['minTargetHeight']:.1f}px < 44px")
                if focus["cardsChecked"] != 16 or focus["obscuredCount"] != 0:
                    failures.append(f"[320x568/coarse/loop+alert] focus visibility failed: {focus}")

                if screenshots_dir:
                    # Focus Chunk 4 Loop quote button using native DOM focus() to exercise CSS scroll-padding
                    page.evaluate(
                        """() => {
                          window.scrollTo(0, 0);
                          const btn = document.querySelector('button[aria-label="Loop Quran or Hadith quote in chunk 4"]');
                          if (btn) btn.focus({ preventScroll: false });
                        }"""
                    )
                    settle_layout(page)
                    page.screenshot(path=str(screenshots_dir / "unpin-320x568-coarse-loop-alert.png"))
                ctx.close()

                # 2a. 360x640 coarse at 125% root text size (CSS html.style.fontSize = '125%') with #loop-bar + #player-alert
                ctx, page = open_page(
                    browser, url, 360, 640, coarse=True, root_font_size_css="125%", fail_audio=True
                )
                activate_banners(page, loop_bar=True, player_alert=True)
                chrome = inspect_chrome(page)
                focus = check_segment_card_focus_visibility(page)
                results.append({"case": "360x640/coarse/125pct-css/loop+alert", "chrome": chrome, "focus": focus})

                if chrome["stickyPosition"] != "static":
                    failures.append(f"[360x640/coarse/125pct-css] expected sticky static, got {chrome['stickyPosition']}")
                if chrome["scrollPaddingTop"] != 0:
                    failures.append(f"[360x640/coarse/125pct-css] expected scroll-padding-top 0, got {chrome['scrollPaddingTop']}")
                if chrome["docScrollWidth"] > chrome["innerWidth"] + 0.5:
                    failures.append(f"[360x640/coarse/125pct-css] horizontal overflow {chrome['docScrollWidth']} > {chrome['innerWidth']}")
                if focus["cardsChecked"] != 16 or focus["obscuredCount"] != 0:
                    failures.append(f"[360x640/coarse/125pct-css] focus visibility failed: {focus}")

                if screenshots_dir:
                    page.evaluate(
                        """() => {
                          window.scrollTo(0, 0);
                          const btn = document.querySelector('button[aria-label="Loop Quran or Hadith quote in chunk 4"]');
                          if (btn) btn.focus({ preventScroll: false });
                        }"""
                    )
                    settle_layout(page)
                    page.screenshot(path=str(screenshots_dir / "unpin-360x640-coarse-125pct.png"))
                ctx.close()

                # 2b. 360x640 coarse at 125% browser font size (20px) with #loop-bar + #player-alert
                ctx, page = open_page(
                    browser, url, 360, 640, coarse=True, font_size_px=20, fail_audio=True
                )
                activate_banners(page, loop_bar=True, player_alert=True)
                chrome = inspect_chrome(page)
                focus = check_segment_card_focus_visibility(page)
                results.append({"case": "360x640/coarse/20px-cdp/loop+alert", "chrome": chrome, "focus": focus})

                if chrome["stickyPosition"] != "static":
                    failures.append(f"[360x640/coarse/20px-cdp] expected sticky static, got {chrome['stickyPosition']}")
                if focus["cardsChecked"] != 16 or focus["obscuredCount"] != 0:
                    failures.append(f"[360x640/coarse/20px-cdp] focus visibility failed: {focus}")
                ctx.close()

                # 3a. 320x568 fine with #loop-bar + #player-alert
                ctx, page = open_page(browser, url, 320, 568, coarse=False, fail_audio=True)
                activate_banners(page, loop_bar=True, player_alert=True)
                chrome = inspect_chrome(page)
                focus = check_segment_card_focus_visibility(page)
                results.append({"case": "320x568/fine/loop+alert", "chrome": chrome, "focus": focus})

                if chrome["stickyPosition"] != "static":
                    failures.append(f"[320x568/fine/loop+alert] expected sticky static, got {chrome['stickyPosition']}")
                if focus["cardsChecked"] != 16 or focus["obscuredCount"] != 0:
                    failures.append(f"[320x568/fine/loop+alert] focus visibility failed: {focus}")
                ctx.close()

                # 3b. 320x568 coarse with #loop-bar only (matches Stitch mockup layout)
                ctx, page = open_page(browser, url, 320, 568, coarse=True, fail_audio=False)
                activate_banners(page, loop_bar=True, player_alert=False)
                chrome = inspect_chrome(page)
                focus = check_segment_card_focus_visibility(page)
                results.append({"case": "320x568/coarse/loop-only", "chrome": chrome, "focus": focus})

                if chrome["stickyPosition"] != "static":
                    failures.append(f"[320x568/coarse/loop-only] expected sticky static, got {chrome['stickyPosition']}")
                if chrome["dockPosition"] != "fixed":
                    failures.append(f"[320x568/coarse/loop-only] expected dock fixed, got {chrome['dockPosition']}")
                if focus["cardsChecked"] != 16 or focus["obscuredCount"] != 0:
                    failures.append(f"[320x568/coarse/loop-only] focus visibility failed: {focus}")

                if screenshots_dir:
                    page.evaluate(
                        """() => {
                          const card = document.getElementById('chunk-3');
                          if (card) card.scrollIntoView({ behavior: 'instant', block: 'start' });
                        }"""
                    )
                    settle_layout(page)
                    page.evaluate(
                        """() => {
                          const btn = document.querySelector('button[aria-label="Loop Quran or Hadith quote in chunk 4"]');
                          if (btn) btn.focus({ preventScroll: false });
                        }"""
                    )
                    settle_layout(page)
                    page.screenshot(path=str(screenshots_dir / "unpin-320x568-coarse-loop-only.png"))
                ctx.close()

                # 4. Bottom dock unpin when .player-dock alone leaves < 160px (above 34em=544px CSS fallback)
                ctx, page = open_page(
                    browser, url, 320, 560, coarse=True, root_font_size_css="175%", fail_audio=True
                )
                activate_banners(page, loop_bar=True, player_alert=True)
                chrome = inspect_chrome(page)
                focus = check_segment_card_focus_visibility(page)
                results.append({"case": "320x560/coarse/175pct-css/dock-unpin", "chrome": chrome, "focus": focus})

                if chrome["dockPosition"] != "static":
                    failures.append(f"[320x560/dock-unpin] expected dock static, got {chrome['dockPosition']}")
                if not chrome["hasUnpinBottom"]:
                    failures.append("[320x560/dock-unpin] expected chrome-unpin-bottom class on <html>")
                if chrome["scrollPaddingBottom"] != 0:
                    failures.append(f"[320x560/dock-unpin] expected scroll-padding-bottom 0, got {chrome['scrollPaddingBottom']}")
                if chrome["bodyPaddingBottom"] != 0:
                    failures.append(f"[320x560/dock-unpin] expected body padding-bottom 0, got {chrome['bodyPaddingBottom']}")
                if focus["cardsChecked"] != 16 or focus["obscuredCount"] != 0:
                    failures.append(f"[320x560/dock-unpin] focus visibility failed: {focus}")
                ctx.close()

                # 5. Banner dismissal restores pinned state cleanly with zero ResizeObserver oscillation
                ctx, page = open_page(browser, url, 360, 640, coarse=True, fail_audio=True)
                activate_banners(page, loop_bar=True, player_alert=True)
                before_dismiss = inspect_chrome(page)
                if not before_dismiss["hasUnpinTop"]:
                    failures.append("[360x640/restore] expected chrome-unpin-top while loop+alert active")

                page.evaluate(
                    """() => {
                      window.__chromeClassMutations = [];
                      const obs = new MutationObserver(() => {
                        const cls = document.documentElement.className;
                        window.__chromeClassMutations.push(cls);
                      });
                      obs.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
                      window.__chromeObs = obs;
                    }"""
                )
                page.click("#btn-alert-dismiss")
                page.click("#btn-loop-clear")
                settle_layout(page, ms=300)
                mutations = page.evaluate(
                    """() => {
                      if (window.__chromeObs) window.__chromeObs.disconnect();
                      return window.__chromeClassMutations || [];
                    }"""
                )
                after_dismiss = inspect_chrome(page)
                results.append(
                    {
                        "case": "360x640/coarse/restore-pinning",
                        "before": before_dismiss,
                        "after": after_dismiss,
                        "mutationCount": len(mutations),
                    }
                )
                if after_dismiss["hasUnpinTop"] or after_dismiss["hasUnpinBottom"]:
                    failures.append(
                        f"[360x640/restore] expected pinned state restored, got top={after_dismiss['hasUnpinTop']} bottom={after_dismiss['hasUnpinBottom']}"
                    )
                if after_dismiss["stickyPosition"] != "sticky" or after_dismiss["dockPosition"] != "fixed":
                    failures.append(
                        f"[360x640/restore] expected sticky/fixed restored, got {after_dismiss['stickyPosition']}/{after_dismiss['dockPosition']}"
                    )
                if len(mutations) > 4:
                    failures.append(
                        f"[360x640/restore] excessive class mutations ({len(mutations)}) indicating ResizeObserver oscillation: {mutations}"
                    )
                ctx.close()

                # 6. Desktop 1280x800 and taller mobile 390x844 stay pinned
                for vw, vh, is_coarse in [(1280, 800, False), (390, 844, True)]:
                    ctx, page = open_page(browser, url, vw, vh, coarse=is_coarse)
                    activate_banners(page, loop_bar=True, player_alert=False)
                    chrome = inspect_chrome(page)
                    results.append({"case": f"{vw}x{vh}/pinned-check", "chrome": chrome})
                    if chrome["stickyPosition"] != "sticky" or chrome["dockPosition"] != "fixed":
                        failures.append(
                            f"[{vw}x{vh}/pinned-check] expected sticky/fixed, got {chrome['stickyPosition']}/{chrome['dockPosition']}"
                        )
                    if chrome["hasUnpinTop"] or chrome["hasUnpinBottom"]:
                        failures.append(f"[{vw}x{vh}/pinned-check] unexpected unpin class on tall viewport")
                    ctx.close()
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    print("DYNAMIC_CHROME_UNPIN_RESULTS=" + json.dumps(results, indent=2))
    if failures:
        print(f"FAILED ({len(failures)} issues):")
        for f in failures:
            print("  -", f)
        return 1

    print("ALL_DYNAMIC_CHROME_UNPIN_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verify dynamic chrome unpinning and focus visibility.")
    parser.add_argument("--screenshots-dir", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(run_suite(args.screenshots_dir))


if __name__ == "__main__":
    main()
