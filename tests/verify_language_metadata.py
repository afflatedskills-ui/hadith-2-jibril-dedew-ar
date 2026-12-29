#!/usr/bin/env python3
"""
Playwright regression check for WCAG 2.2 SC 3.1.1 (Language of Page) and
SC 3.1.2 (Language of Parts):
- Root <html lang="ar" dir="ltr"> and LTR computed layout direction
- Pure Arabic <title> (contains Arabic script, no ASCII Latin characters)
- Explicit lang="en" on all static English UI chrome containers in index.html
  (.skip-link, header.site-header, #sticky-controls, #hint-banner,
   initial .loading-state, #live-status, #live-alert, #shortcuts-dialog,
   footer.player-dock)
- Explicit lang="en" on dynamically rendered .segment-header (16 chunks),
  .loading-state, and .transcript-error containers
- Preserved explicit lang="ar" and dir="rtl" on nested Arabic elements
  (header h1, speaker span, #active-word-preview, and all 16 .arabic-block elements)
- Effective resolved language (nearest [lang] ancestor) for English UI controls
  vs Arabic transcript/labels

Usage:
  python3 tests/verify_language_metadata.py
  python3 tests/verify_language_metadata.py --screenshot-dir /tmp/lang-screenshots
"""

import argparse
import functools
import http.server
import re
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent


class GatedHandler(http.server.SimpleHTTPRequestHandler):
    gate: threading.Event | None = None
    fail_transcript: bool = False

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        if self.path.split("?", 1)[0].endswith("/data/transcript.json"):
            if self.gate is not None:
                self.gate.wait(timeout=5.0)
            if self.fail_transcript:
                self.send_response(500)
                self.send_header("Content-Type", "text/plain")
                body = b"Internal Server Error"
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
        super().do_GET()


class ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start_static_server(directory: Path):
    handler = functools.partial(GatedHandler, directory=str(directory))
    httpd = ThreadingTCPServer(("127.0.0.1", 0), handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, port


def run_suite(screenshot_dir: Path | None = None) -> int:
    failures: list[str] = []

    # Static check on index.html for initial .loading-state before JS runs
    index_html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
    if not re.search(r'<div\s+class="loading-state"\s+lang="en"\s*>', index_html):
        failures.append('[Static] Initial .loading-state in index.html must declare lang="en"')

    httpd, port = start_static_server(REPO_ROOT)
    url = f"http://127.0.0.1:{port}/index.html"

    if screenshot_dir:
        screenshot_dir.mkdir(parents=True, exist_ok=True)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                # --------------------------------------------------------------
                # Scenario 1: Loaded page root lang, title, static & dynamic chrome
                # --------------------------------------------------------------
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()
                page.route("**://fonts.googleapis.com/**", lambda r: r.abort())
                page.route("**://fonts.gstatic.com/**", lambda r: r.abort())

                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_selector(".segment-card", timeout=5000)

                meta = page.evaluate(
                    """() => {
                      const html = document.documentElement;
                      const resolvedLang = (el) => {
                        const nearest = el ? el.closest('[lang]') : null;
                        return nearest ? nearest.getAttribute('lang') : null;
                      };

                      const staticChromeSelectors = [
                        '.skip-link',
                        'header.site-header',
                        '#sticky-controls',
                        '#hint-banner',
                        '#live-status',
                        '#live-alert',
                        '#shortcuts-dialog',
                        'footer.player-dock',
                      ];
                      const staticChrome = {};
                      for (const sel of staticChromeSelectors) {
                        const el = document.querySelector(sel);
                        staticChrome[sel] = el ? el.getAttribute('lang') : null;
                      }

                      const segHeaders = Array.from(document.querySelectorAll('.segment-header')).map((el) => ({
                        lang: el.getAttribute('lang'),
                        playLang: resolvedLang(el.querySelector('.segment-play-btn')),
                        loopLang: resolvedLang(el.querySelector('.segment-loop-btn')),
                        ytLang: resolvedLang(el.querySelector('.yt-jump')),
                      }));

                      const arabicBlocks = Array.from(document.querySelectorAll('.arabic-block')).map((el) => ({
                        lang: el.getAttribute('lang'),
                        dir: el.getAttribute('dir'),
                        firstWordLang: resolvedLang(el.querySelector('.word')),
                      }));

                      const nestedArabic = [
                        { name: 'h1', el: document.querySelector('header.site-header h1') },
                        { name: 'speaker', el: document.querySelector('header.site-header .subtitle span[lang]') },
                        { name: 'active-word-preview', el: document.getElementById('active-word-preview') },
                      ].map(({ name, el }) => ({
                        name,
                        lang: el ? el.getAttribute('lang') : null,
                        dir: el ? el.getAttribute('dir') : null,
                        resolved: resolvedLang(el),
                      }));

                      const resolvedEnglishControls = {
                        eyebrow: resolvedLang(document.querySelector('.eyebrow')),
                        ytSource: resolvedLang(document.getElementById('yt-source-link')),
                        toggleVowels: resolvedLang(document.getElementById('toggle-vowels')),
                        firstChunkPill: resolvedLang(document.querySelector('.chunk-pill')),
                        shortcutsTitle: resolvedLang(document.getElementById('shortcuts-title')),
                        playerAlertText: resolvedLang(document.getElementById('player-alert-text')),
                        activeChunkBadge: resolvedLang(document.getElementById('active-chunk-badge')),
                        btnPlayPause: resolvedLang(document.getElementById('btn-play-pause')),
                      };

                      return {
                        htmlLang: html.getAttribute('lang'),
                        htmlDir: html.getAttribute('dir'),
                        computedDir: getComputedStyle(html).direction,
                        title: document.title,
                        overflowX: html.scrollWidth > window.innerWidth + 0.5,
                        staticChrome,
                        segHeaders,
                        arabicBlocks,
                        nestedArabic,
                        resolvedEnglishControls,
                      };
                    }"""
                )

                if meta["htmlLang"] != "ar":
                    failures.append(f'[Root] Expected html[lang="ar"], got {meta["htmlLang"]!r}')
                if meta["htmlDir"] != "ltr" or meta["computedDir"] != "ltr":
                    failures.append(
                        f'[Root] Expected html[dir="ltr"] and LTR computed direction, got dir={meta["htmlDir"]!r}, computed={meta["computedDir"]!r}'
                    )
                if meta["overflowX"]:
                    failures.append("[Layout] Unexpected horizontal overflow on desktop viewport")

                title = meta["title"]
                has_arabic = bool(re.search(r"[\u0600-\u06FF]", title))
                has_latin = bool(re.search(r"[A-Za-z]", title))
                if not has_arabic or has_latin:
                    failures.append(f"[Title] Expected pure Arabic document.title, got {title!r}")

                for sel, lang in meta["staticChrome"].items():
                    if lang != "en":
                        failures.append(f'[StaticChrome] Expected {sel} to have lang="en", got {lang!r}')

                if len(meta["segHeaders"]) != 16:
                    failures.append(f'[Segments] Expected 16 .segment-header elements, got {len(meta["segHeaders"])}')
                for idx, sh in enumerate(meta["segHeaders"]):
                    if sh["lang"] != "en" or sh["playLang"] != "en" or sh["loopLang"] != "en" or sh["ytLang"] != "en":
                        failures.append(f"[Segments] Chunk {idx + 1} .segment-header lang invalid: {sh}")

                if len(meta["arabicBlocks"]) != 16:
                    failures.append(f'[ArabicBlocks] Expected 16 .arabic-block elements, got {len(meta["arabicBlocks"])}')
                for idx, ab in enumerate(meta["arabicBlocks"]):
                    if ab["lang"] != "ar" or ab["dir"] != "rtl" or ab["firstWordLang"] != "ar":
                        failures.append(f"[ArabicBlocks] Chunk {idx + 1} .arabic-block lang/dir invalid: {ab}")

                for item in meta["nestedArabic"]:
                    if item["lang"] != "ar" or item["dir"] != "rtl" or item["resolved"] != "ar":
                        failures.append(f"[NestedArabic] {item['name']} must retain lang='ar' dir='rtl': {item}")

                for name, lang in meta["resolvedEnglishControls"].items():
                    if lang != "en":
                        failures.append(f"[ResolvedEnglish] Expected {name} to resolve to 'en', got {lang!r}")

                if screenshot_dir:
                    page.screenshot(path=str(screenshot_dir / "desktop-ltr-arabic-root.png"))

                context.close()

                # --------------------------------------------------------------
                # Scenario 2: Dynamic loading state & HTTP 500 error state
                # --------------------------------------------------------------
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()
                page.route("**://fonts.googleapis.com/**", lambda r: r.abort())
                page.route("**://fonts.gstatic.com/**", lambda r: r.abort())

                release_loading = threading.Event()
                GatedHandler.gate = release_loading
                GatedHandler.fail_transcript = True
                try:
                    page.goto(url, wait_until="domcontentloaded")
                    page.wait_for_selector("#segments-container .loading-state", timeout=5000)
                    # Wait briefly to ensure app.js loadTranscript() has replaced the initial .loading-state
                    page.wait_for_timeout(150)

                    loading_lang = page.evaluate(
                        """() => {
                          const el = document.querySelector('#segments-container .loading-state');
                          return el ? el.getAttribute('lang') : null;
                        }"""
                    )
                    if loading_lang != "en":
                        failures.append(f'[Loading] Expected dynamic .loading-state to have lang="en", got {loading_lang!r}')

                    release_loading.set()
                    page.wait_for_selector(".transcript-error", timeout=5000)

                    error_meta = page.evaluate(
                        """() => {
                          const box = document.querySelector('.transcript-error');
                          const btn = document.querySelector('.transcript-retry-btn');
                          const resolvedLang = (el) => {
                            const nearest = el ? el.closest('[lang]') : null;
                            return nearest ? nearest.getAttribute('lang') : null;
                          };
                          return {
                            boxLang: box ? box.getAttribute('lang') : null,
                            retryResolvedLang: resolvedLang(btn),
                          };
                        }"""
                    )
                    if error_meta["boxLang"] != "en" or error_meta["retryResolvedLang"] != "en":
                        failures.append(f'[Error] Expected .transcript-error and retry button to be lang="en": {error_meta}')
                finally:
                    release_loading.set()
                    GatedHandler.gate = None
                    GatedHandler.fail_transcript = False

                context.close()
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    if failures:
        print(f"LANGUAGE_METADATA_FAILED ({len(failures)} issues):")
        for f in failures:
            print("  -", f)
        return 1

    print("ALL_LANGUAGE_METADATA_CHECKS_PASSED")
    return 0


def main():
    parser = argparse.ArgumentParser(description="Verify WCAG 2.2 SC 3.1.1 and 3.1.2 language metadata.")
    parser.add_argument("--screenshot-dir", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(run_suite(screenshot_dir=args.screenshot_dir))


if __name__ == "__main__":
    main()
