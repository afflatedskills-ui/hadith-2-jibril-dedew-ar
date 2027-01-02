(() => {
  const audio = document.getElementById("audio-el");
  const segmentsContainer = document.getElementById("segments-container");
  const stickyControls = document.getElementById("sticky-controls");
  const playerDock = document.querySelector(".player-dock");
  const chunkNav = document.getElementById("chunk-nav");
  const seekSlider = document.getElementById("seek-slider");
  const timeCurrent = document.getElementById("time-current");
  const timeTotal = document.getElementById("time-total");
  const activeChunkBadge = document.getElementById("active-chunk-badge");
  const activeWordPreview = document.getElementById("active-word-preview");
  const liveStatus = document.getElementById("live-status");
  const liveAlert = document.getElementById("live-alert");

  const btnPlayPause = document.getElementById("btn-play-pause");
  const iconPlay = document.getElementById("icon-play");
  const iconPause = document.getElementById("icon-pause");
  const btnPrevChunk = document.getElementById("btn-prev-chunk");
  const btnNextChunk = document.getElementById("btn-next-chunk");
  const btnBack5 = document.getElementById("btn-back-5");
  const btnFwd5 = document.getElementById("btn-fwd-5");
  const btnSpeed = document.getElementById("btn-speed");

  const toggleVowels = document.getElementById("toggle-vowels");
  const toggleNotes = document.getElementById("toggle-notes");
  const toggleAutoscroll = document.getElementById("toggle-autoscroll");
  const toggleChunkMode = document.getElementById("toggle-chunk-mode");
  const toggleLoop = document.getElementById("toggle-loop");
  const toggleLoopRange = document.getElementById("toggle-loop-range");
  const toggleTheme = document.getElementById("toggle-theme");
  const btnShortcuts = document.getElementById("btn-shortcuts");
  const shortcutsDialog = document.getElementById("shortcuts-dialog");
  const shortcutsBody = shortcutsDialog ? shortcutsDialog.querySelector(".shortcuts-body") : null;
  const btnCloseShortcuts = document.getElementById("btn-close-shortcuts");

  const loopBar = document.getElementById("loop-bar");
  const loopBarText = document.getElementById("loop-bar-text");
  const loopBarCount = document.getElementById("loop-bar-count");
  const btnLoopRepick = document.getElementById("btn-loop-repick");
  const btnLoopClear = document.getElementById("btn-loop-clear");

  const playerAlert = document.getElementById("player-alert");
  const playerAlertText = document.getElementById("player-alert-text");
  const btnAlertRetry = document.getElementById("btn-alert-retry");
  const btnAlertDismiss = document.getElementById("btn-alert-dismiss");

  const SPEEDS = [0.75, 1, 1.15, 1.25, 1.5];
  const THEMES = ["auto", "light", "dark"];
  const LOOP_TAIL_PAD = 0.12;
  const MIN_READING_BAND = 160;
  const CHROME_UNPIN_HYSTERESIS = 24;
  const REPIN_READING_BAND = MIN_READING_BAND + CHROME_UNPIN_HYSTERESIS;
  const PROGRESSIVE_BATCH_SIZE = 2;
  const PROGRESSIVE_BATCH_WORD_BUDGET = 108;

  let data = null;
  let words = []; // Flat sorted array: { idx, segIdx, s, e, el, v, vf }
  let segmentEls = [];
  let segmentWordRanges = []; // Per-segment { start, end } indices into words[]
  let segmentVowelState = []; // Per-segment boolean: true if full vowels applied
  let segmentNoteTargets = []; // Per-segment { ar } DOM containers and anchor nodes
  let segmentNotesHydrated = []; // Per-segment boolean: true if .visual-note spans inserted
  let chunkPillEls = [];
  let segmentPlayBtns = [];
  let segmentLoopBtns = [];
  let segmentQuoteLoopBtns = [];
  let segmentQuotes = []; // Per-segment array of { startIdx, endIdx, segIdx }
  let activeWordIdx = -1;
  let activeSegIdx = 0;
  let rafId = null;
  let themeSwitchRaf1 = null;
  let themeSwitchRaf2 = null;
  let isSeeking = false;
  let lastTimeText = "";
  let lastSliderVal = "";
  let chromeOffsetRafId = null;
  let lastScrollPaddingTop = "";
  let lastScrollPaddingBottom = "";
  let lastBodyPaddingBottom = "";
  let lastDockHeight = 0;
  let isTopUnpinned = false;
  let isBottomUnpinned = false;
  let lastLoopWrapAt = 0;
  let pendingSeekHandler = null;
  let pendingSeekedHandler = null;
  let pendingSeekTarget = null;
  let pendingSeekToken = 0;
  let lastRequestedSeekSec = null;
  let statusTimerId = null;
  let statusToken = 0;
  let alertTimerId = null;
  let alertToken = 0;
  let activeAlertRetry = null;
  let activeAlertSource = null;
  let lastAudioErrorAt = 0;
  let audioLoadFailed = false;
  let transcriptLoadToken = 0;
  let vowelsPromise = null;
  let vowelsLoaded = false;
  let vowelsToggleToken = 0;
  let vowelsBatchToken = 0;
  let vowelsBatchCancel = null;
  let notesPromise = null;
  let notesData = null;
  let notesToggleToken = 0;
  let notesBatchToken = 0;
  let notesBatchCancel = null;

  const state = {
    fullVowels: false,
    showNotes: false,
    autoScroll: true,
    singleChunk: false,
    loopChunk: false,
    // Word-range (A–B) loop state
    pickMode: "idle", // "idle" | "start" | "end"
    pickStartIdx: null,
    loopRange: null, // { startIdx, endIdx, label? }
    activeQuoteLoop: null, // { segIdx, quotePos }
    loopCount: 1,
    speedIdx: 1,
    themeIdx: 0,
    targetChunkEnd: null,
  };

  const reducedMotionQuery =
    typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)")
      : null;
  let isReducedMotion = reducedMotionQuery ? reducedMotionQuery.matches : false;

  if (reducedMotionQuery) {
    const handleReducedMotionChange = (event) => {
      isReducedMotion = Boolean(event.matches);
    };
    if (typeof reducedMotionQuery.addEventListener === "function") {
      reducedMotionQuery.addEventListener("change", handleReducedMotionChange);
    } else if (typeof reducedMotionQuery.addListener === "function") {
      reducedMotionQuery.addListener(handleReducedMotionChange);
    }
  }

  function prefersReducedMotion() {
    if (reducedMotionQuery) {
      isReducedMotion = Boolean(reducedMotionQuery.matches);
    }
    return isReducedMotion;
  }

  function scrollBehavior() {
    return prefersReducedMotion() ? "auto" : "smooth";
  }

  function getViewportHeight() {
    const innerH = window.innerHeight;
    const vvH =
      window.visualViewport &&
      Number.isFinite(window.visualViewport.height) &&
      window.visualViewport.height > 0
        ? window.visualViewport.height
        : innerH;
    return Math.min(innerH, vvH);
  }

  function getPinnedStickyHeight(measuredStickyHeight) {
    if (!chunkNav || measuredStickyHeight <= 0) return measuredStickyHeight;
    if (getComputedStyle(chunkNav).flexWrap !== "wrap") return measuredStickyHeight;
    const firstPill = chunkNav.querySelector(".chunk-pill");
    if (!firstPill) return measuredStickyHeight;
    const pillHeight = firstPill.getBoundingClientRect().height;
    if (!Number.isFinite(pillHeight) || pillHeight <= 0) return measuredStickyHeight;
    const chunkNavStyle = getComputedStyle(chunkNav);
    const padBlock =
      (parseFloat(chunkNavStyle.paddingTop) || 0) +
      (parseFloat(chunkNavStyle.paddingBottom) || 0);
    const singleRowChunkHeight = pillHeight + padBlock;
    const actualChunkHeight = chunkNav.getBoundingClientRect().height;
    const extraWrappedHeight = Math.max(0, actualChunkHeight - singleRowChunkHeight);
    return Math.max(0, Math.ceil(measuredStickyHeight - extraWrappedHeight));
  }

  function ensureActiveElementUncovered() {
    if (!playerDock || !isPinnedElement(playerDock)) return;
    if (shortcutsDialog && shortcutsDialog.open) return;

    const activeEl = document.activeElement;
    if (!activeEl || activeEl === document.body || activeEl === document.documentElement) return;
    if (!isVisibleFocusable(activeEl)) return;
    if (playerDock.contains(activeEl)) return;
    if (stickyControls && stickyControls.contains(activeEl)) return;
    if (shortcutsDialog && shortcutsDialog.contains(activeEl)) return;

    const elRect = activeEl.getBoundingClientRect();
    if (elRect.width <= 0 || elRect.height <= 0) return;

    const dockRect = playerDock.getBoundingClientRect();
    const viewportHeight = getViewportHeight();
    if (
      !Number.isFinite(dockRect.top) ||
      dockRect.top <= 0 ||
      !Number.isFinite(viewportHeight) ||
      viewportHeight <= 0
    ) {
      return;
    }

    const bottomLimit = dockRect.top - 16;
    if (elRect.bottom <= bottomLimit || elRect.top >= viewportHeight) return;

    let delta = Math.ceil(elRect.bottom - bottomLimit);
    const topClear =
      stickyControls && isPinnedElement(stickyControls)
        ? Math.ceil(stickyControls.getBoundingClientRect().bottom) + 12
        : 0;
    const maxDelta = Math.floor(elRect.top - topClear);
    if (maxDelta <= 0) return;
    delta = Math.min(delta, maxDelta);
    if (delta > 0) {
      window.scrollBy({ top: delta, behavior: scrollBehavior() });
    }
  }

  function syncChromeOffsets() {
    if (chromeOffsetRafId !== null) {
      cancelAnimationFrame(chromeOffsetRafId);
      chromeOffsetRafId = null;
    }

    const root = document.documentElement;
    const rootStyle = root.style;
    const bodyStyle = document.body.style;
    let stickyHeight = 0;
    let pinnedStickyHeight = 0;
    let dockHeight = 0;

    if (stickyControls) {
      const h = Math.ceil(stickyControls.getBoundingClientRect().height);
      if (Number.isFinite(h) && h > 0) {
        stickyHeight = h;
        pinnedStickyHeight = getPinnedStickyHeight(h);
      }
    }
    if (playerDock) {
      const h = Math.ceil(playerDock.getBoundingClientRect().height);
      if (Number.isFinite(h) && h > 0) {
        dockHeight = h;
      }
    }

    const viewportHeight = getViewportHeight();
    let nextTopUnpinned = isTopUnpinned;
    let nextBottomUnpinned = isBottomUnpinned;
    if (Number.isFinite(viewportHeight) && viewportHeight > 0 && (stickyHeight > 0 || dockHeight > 0)) {
      const dockOnlyBand = viewportHeight - dockHeight;
      nextBottomUnpinned = isBottomUnpinned
        ? dockOnlyBand < REPIN_READING_BAND
        : dockOnlyBand < MIN_READING_BAND;

      const combinedBand = viewportHeight - pinnedStickyHeight - dockHeight;
      nextTopUnpinned = nextBottomUnpinned
        ? true
        : isTopUnpinned
          ? combinedBand < REPIN_READING_BAND
          : combinedBand < MIN_READING_BAND;
    }

    if (nextTopUnpinned !== isTopUnpinned) {
      isTopUnpinned = nextTopUnpinned;
      root.classList.toggle("chrome-unpin-top", isTopUnpinned);
    }
    if (nextBottomUnpinned !== isBottomUnpinned) {
      isBottomUnpinned = nextBottomUnpinned;
      root.classList.toggle("chrome-unpin-bottom", isBottomUnpinned);
    }

    const nextScrollPaddingTop = isTopUnpinned
      ? ""
      : stickyHeight > 0
        ? `calc(${stickyHeight}px + 0.75rem)`
        : lastScrollPaddingTop;
    if (nextScrollPaddingTop !== lastScrollPaddingTop) {
      lastScrollPaddingTop = nextScrollPaddingTop;
      rootStyle.scrollPaddingTop = nextScrollPaddingTop;
    }

    const nextScrollPaddingBottom = isBottomUnpinned
      ? ""
      : dockHeight > 0
        ? `calc(${dockHeight}px + 1rem)`
        : lastScrollPaddingBottom;
    if (nextScrollPaddingBottom !== lastScrollPaddingBottom) {
      lastScrollPaddingBottom = nextScrollPaddingBottom;
      rootStyle.scrollPaddingBottom = nextScrollPaddingBottom;
    }

    const nextBodyPaddingBottom = isBottomUnpinned
      ? ""
      : dockHeight > 0
        ? `calc(${dockHeight}px + 1.5rem)`
        : lastBodyPaddingBottom;
    if (nextBodyPaddingBottom !== lastBodyPaddingBottom) {
      lastBodyPaddingBottom = nextBodyPaddingBottom;
      bodyStyle.paddingBottom = nextBodyPaddingBottom;
    }

    const prevDockHeight = lastDockHeight;
    lastDockHeight = dockHeight;
    if (prevDockHeight > 0 && dockHeight > prevDockHeight) {
      ensureActiveElementUncovered();
    }
  }

  function scheduleChromeOffsetSync() {
    if (chromeOffsetRafId !== null) return;
    chromeOffsetRafId = requestAnimationFrame(() => {
      chromeOffsetRafId = null;
      syncChromeOffsets();
    });
  }

  function formatTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "00:00";
    const total = Math.floor(sec);
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function announceStatus(msg) {
    if (!liveStatus) return;
    if (statusTimerId !== null) {
      clearTimeout(statusTimerId);
      statusTimerId = null;
    }
    const token = ++statusToken;
    liveStatus.textContent = "";
    if (!msg) return;
    statusTimerId = setTimeout(() => {
      if (token !== statusToken) return;
      statusTimerId = null;
      liveStatus.textContent = msg;
    }, 50);
  }

  function isVisibleFocusable(el) {
    if (!el || !el.isConnected || el.hidden || el.disabled) return false;
    if (el.closest("[hidden]")) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden") return false;
    return true;
  }

  function restoreFocusFromAlert() {
    if (isVisibleFocusable(btnPlayPause)) {
      btnPlayPause.focus();
      return;
    }
    if (playerDock) {
      const candidates = playerDock.querySelectorAll(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      );
      for (const candidate of candidates) {
        if (playerAlert && playerAlert.contains(candidate)) continue;
        if (isVisibleFocusable(candidate)) {
          candidate.focus();
          return;
        }
      }
    }
    const transcriptRoot = document.getElementById("transcript-root");
    if (transcriptRoot && transcriptRoot.isConnected) {
      transcriptRoot.focus();
    }
  }

  function announceAlert(msg, options = {}) {
    if (!playerAlert || !playerAlertText) return;
    const {
      onRetry = null,
      dismissible = true,
      retryLabel = "Retry",
      source = null,
    } = options;

    if (alertTimerId !== null) {
      clearTimeout(alertTimerId);
      alertTimerId = null;
    }
    const token = ++alertToken;

    activeAlertRetry = typeof onRetry === "function" ? onRetry : null;
    activeAlertSource = source;

    if (btnAlertRetry) {
      btnAlertRetry.textContent = retryLabel;
      btnAlertRetry.hidden = !activeAlertRetry;
    }
    if (btnAlertDismiss) {
      btnAlertDismiss.hidden = !dismissible;
    }

    playerAlert.hidden = false;
    playerAlertText.textContent = msg || "";
    document.body.classList.add("has-player-alert");

    if (liveAlert) {
      liveAlert.textContent = "";
      if (msg) {
        alertTimerId = setTimeout(() => {
          if (token !== alertToken) return;
          alertTimerId = null;
          liveAlert.textContent = msg;
        }, 50);
      }
    }

    syncChromeOffsets();
  }

  function clearAlert() {
    const focusWasInAlert = Boolean(
      playerAlert && document.activeElement && playerAlert.contains(document.activeElement)
    );

    if (alertTimerId !== null) {
      clearTimeout(alertTimerId);
      alertTimerId = null;
    }
    alertToken += 1;
    activeAlertRetry = null;
    activeAlertSource = null;

    if (liveAlert) liveAlert.textContent = "";
    if (playerAlertText) playerAlertText.textContent = "";
    if (btnAlertRetry) btnAlertRetry.hidden = true;
    if (playerAlert) playerAlert.hidden = true;

    document.body.classList.remove("has-player-alert");
    syncChromeOffsets();

    if (focusWasInAlert) {
      restoreFocusFromAlert();
    }
  }

  function getAudioDuration() {
    if (Number.isFinite(audio.duration) && audio.duration > 0) return audio.duration;
    return data ? data.duration : 0;
  }

  function getActiveLoopBounds() {
    const dur = getAudioDuration();
    if (state.loopRange) {
      const startW = words[state.loopRange.startIdx];
      const endW = words[state.loopRange.endIdx];
      if (!startW || !endW) return null;
      const start = Math.max(0, startW.s);
      const end = dur > 0 ? Math.min(dur, endW.e + LOOP_TAIL_PAD) : endW.e + LOOP_TAIL_PAD;
      return { start, end, kind: "range" };
    }
    if (state.loopChunk && data && data.segments[activeSegIdx]) {
      const seg = data.segments[activeSegIdx];
      const start = Math.max(0, seg.s);
      const end = dur > 0 ? Math.min(dur, seg.e + LOOP_TAIL_PAD) : seg.e + LOOP_TAIL_PAD;
      return { start, end, kind: "chunk" };
    }
    return null;
  }

  function updateLoopVisuals() {
    // Clear existing loop-range classes
    for (let i = 0; i < words.length; i++) {
      const cl = words[i].el.classList;
      if (cl.contains("is-loop-range")) cl.remove("is-loop-range");
      if (cl.contains("is-loop-start")) cl.remove("is-loop-start");
      if (cl.contains("is-loop-end")) cl.remove("is-loop-end");
    }

    if (state.pickMode === "end" && state.pickStartIdx !== null && words[state.pickStartIdx]) {
      words[state.pickStartIdx].el.classList.add("is-loop-range", "is-loop-start");
    } else if (state.loopRange) {
      const { startIdx, endIdx } = state.loopRange;
      for (let i = startIdx; i <= endIdx; i++) {
        if (words[i]) words[i].el.classList.add("is-loop-range");
      }
      if (words[startIdx]) words[startIdx].el.classList.add("is-loop-start");
      if (words[endIdx]) words[endIdx].el.classList.add("is-loop-end");
    }

    document.body.classList.toggle("is-picking-loop", state.pickMode !== "idle");

    // Per-chunk loop buttons
    segmentLoopBtns.forEach((btn, i) => {
      const pressed = state.loopChunk && !state.loopRange && activeSegIdx === i;
      btn.setAttribute("aria-pressed", String(pressed));
    });

    segmentQuoteLoopBtns.forEach((btn, i) => {
      if (!btn) return;
      const pressed = Boolean(state.loopRange && state.activeQuoteLoop && state.activeQuoteLoop.segIdx === i);
      btn.setAttribute("aria-pressed", String(pressed));
    });

    // Toolbar chips
    toggleLoop.setAttribute("aria-pressed", String(state.loopChunk && !state.loopRange));
    toggleLoopRange.setAttribute("aria-pressed", String(state.pickMode !== "idle" || Boolean(state.loopRange)));

    // Loop status bar in player dock
    const activeEl = document.activeElement;
    const focusWasInLoopBar = Boolean(loopBar && activeEl && loopBar.contains(activeEl));
    const focusWasOnRepick = Boolean(btnLoopRepick && activeEl === btnLoopRepick);

    if (state.pickMode === "start") {
      loopBar.hidden = false;
      loopBarText.textContent = "Tap the start word (A) to loop";
      loopBarCount.hidden = true;
      btnLoopRepick.hidden = true;
      btnLoopClear.textContent = "Cancel";
    } else if (state.pickMode === "end") {
      loopBar.hidden = false;
      const startW = words[state.pickStartIdx];
      loopBarText.textContent = `Start set (${startW ? formatTime(startW.s) : "A"}) · Tap the end word (B)`;
      loopBarCount.hidden = true;
      btnLoopRepick.hidden = true;
      btnLoopClear.textContent = "Cancel";
    } else if (state.loopRange) {
      const startW = words[state.loopRange.startIdx];
      const endW = words[state.loopRange.endIdx];
      const count = state.loopRange.endIdx - state.loopRange.startIdx + 1;
      const prefix = state.loopRange.label ? `${state.loopRange.label} · ` : "";
      loopBar.hidden = false;
      loopBarText.textContent = `${prefix}${formatTime(startW.s)} – ${formatTime(endW.e)} (${count} ${count === 1 ? "word" : "words"})`;
      loopBarCount.hidden = false;
      loopBarCount.textContent = `×${state.loopCount}`;
      btnLoopRepick.hidden = false;
      btnLoopClear.textContent = "Clear";
    } else if (state.loopChunk && data && data.segments[activeSegIdx]) {
      const seg = data.segments[activeSegIdx];
      loopBar.hidden = false;
      loopBarText.textContent = `Looping Chunk ${activeSegIdx + 1} (${formatTime(seg.s)} – ${formatTime(seg.e)})`;
      loopBarCount.hidden = false;
      loopBarCount.textContent = `×${state.loopCount}`;
      btnLoopRepick.hidden = true;
      btnLoopClear.textContent = "Clear";
    } else {
      loopBar.hidden = true;
    }

    if (focusWasOnRepick && !loopBar.hidden && btnLoopRepick.hidden) {
      if (btnLoopClear && btnLoopClear.isConnected && !btnLoopClear.hidden && !btnLoopClear.disabled) {
        btnLoopClear.focus({ preventScroll: true });
      } else if (btnPlayPause && btnPlayPause.isConnected && !btnPlayPause.hidden && !btnPlayPause.disabled) {
        btnPlayPause.focus({ preventScroll: true });
      }
    } else if (focusWasInLoopBar && loopBar.hidden) {
      if (btnPlayPause && btnPlayPause.isConnected && !btnPlayPause.hidden && !btnPlayPause.disabled) {
        btnPlayPause.focus({ preventScroll: true });
      }
    }

    const hasLoopBar = !loopBar.hidden;
    document.body.classList.toggle("has-loop-bar", hasLoopBar);
    syncChromeOffsets();
    syncPlaybackControls();
  }

  function clearAllLoops(silent = false) {
    state.pickMode = "idle";
    state.pickStartIdx = null;
    state.loopRange = null;
    state.activeQuoteLoop = null;
    state.loopChunk = false;
    state.loopCount = 1;
    updateLoopVisuals();
    if (!silent) announceStatus("Loop cleared");
  }

  function startWordRangePick() {
    if (!words.length) return;
    state.loopChunk = false;
    state.loopRange = null;
    state.activeQuoteLoop = null;
    state.pickMode = "start";
    state.pickStartIdx = null;
    state.loopCount = 1;
    updateLoopVisuals();
    announceStatus("Tap the first Arabic word to start looping");
  }

  function setWordRangeLoop(startIdx, endIdx, label = "", quoteMeta = null) {
    const a = Math.max(0, Math.min(startIdx, endIdx));
    const b = Math.min(words.length - 1, Math.max(startIdx, endIdx));
    if (!words[a] || !words[b]) return;

    state.pickMode = "idle";
    state.pickStartIdx = null;
    state.loopChunk = false;
    state.singleChunk = false;
    state.targetChunkEnd = null;
    state.loopRange = { startIdx: a, endIdx: b, label };
    state.activeQuoteLoop = quoteMeta;
    state.loopCount = 1;
    lastLoopWrapAt = 0;

    applyBodyClasses();
    updateLoopVisuals();
    setActiveSegment(words[a].segIdx, false);
    updateSpokenStyling(a, words[a].segIdx);
    seekTo(words[a].s, true);
    announceStatus(`Looping ${b - a + 1} words from ${formatTime(words[a].s)} to ${formatTime(words[b].e)}`);
  }

  function loopChunkAt(segIdx) {
    if (!data || !data.segments[segIdx]) return;
    // Toggle off if already looping this exact chunk
    if (state.loopChunk && !state.loopRange && activeSegIdx === segIdx) {
      clearAllLoops();
      return;
    }
    state.pickMode = "idle";
    state.pickStartIdx = null;
    state.loopRange = null;
    state.activeQuoteLoop = null;
    state.singleChunk = false;
    state.targetChunkEnd = null;
    state.loopChunk = true;
    state.loopCount = 1;
    lastLoopWrapAt = 0;

    applyBodyClasses();
    setActiveSegment(segIdx, true, false);
    updateLoopVisuals();
    seekTo(data.segments[segIdx].s, true);
    announceStatus(`Looping Chunk ${segIdx + 1}`);
  }

  function loopQuoteInChunk(segIdx) {
    const quotes = segmentQuotes[segIdx];
    if (!quotes || !quotes.length) {
      announceStatus(`No quote found in Chunk ${segIdx + 1}`);
      return;
    }
    let nextPos = 0;
    if (state.activeQuoteLoop && state.activeQuoteLoop.segIdx === segIdx) {
      if (quotes.length === 1) {
        clearAllLoops();
        return;
      }
      nextPos = (state.activeQuoteLoop.quotePos + 1) % quotes.length;
    }
    const q = quotes[nextPos];
    const label = quotes.length > 1
      ? `Chunk ${segIdx + 1} quote ${nextPos + 1}/${quotes.length}`
      : `Chunk ${segIdx + 1} quote`;
    setWordRangeLoop(q.startIdx, q.endIdx, label, { segIdx, quotePos: nextPos });
  }

  function renderWordContent(span, text) {
    if (text.includes("«") || text.includes("»")) {
      span.textContent = "";
      for (const part of text.split(/([«»])/)) {
        if (!part) continue;
        if (part === "«" || part === "»") {
          const gm = document.createElement("span");
          gm.className = "quote-mark";
          gm.textContent = part;
          span.appendChild(gm);
        } else {
          span.appendChild(document.createTextNode(part));
        }
      }
    } else {
      span.textContent = text;
    }
  }

  function getWordText(w, fullVowels = state.fullVowels) {
    return fullVowels && w.vf ? w.vf : w.v;
  }

  function partitionSegmentsByViewport() {
    const count = segmentEls.length;
    if (count === 0) return { visible: [], offscreen: [] };
    const vh = getViewportHeight() || window.innerHeight || 800;
    let firstVisible = -1;
    let lastVisible = -1;

    for (let i = 0; i < count; i++) {
      const rect = segmentEls[i].getBoundingClientRect();
      if (rect.bottom > 0 && rect.top < vh) {
        if (firstVisible === -1) firstVisible = i;
        lastVisible = i;
      }
    }

    if (firstVisible === -1) {
      const center = Math.max(0, Math.min(count - 1, activeSegIdx));
      firstVisible = center;
      lastVisible = center;
    }

    // Update strictly viewport-visible cards synchronously on Frame 1
    const visible = [];
    for (let i = firstVisible; i <= lastVisible; i++) {
      visible.push(i);
    }

    // Prioritize the 1-card buffer above/below first, then remaining offscreen cards outward
    const offscreen = [];
    let below = lastVisible + 1;
    let above = firstVisible - 1;
    while (below < count || above >= 0) {
      if (below < count) offscreen.push(below++);
      if (above >= 0) offscreen.push(above--);
    }

    return { visible, offscreen };
  }

  function scheduleProgressiveQueue(queue, isTokenValid, processSegment) {
    if (!queue.length) return null;
    let cursor = 0;
    let rafHandle = null;
    let cancelled = false;

    const cancel = () => {
      cancelled = true;
      if (rafHandle !== null) {
        cancelAnimationFrame(rafHandle);
        rafHandle = null;
      }
    };

    const runBatch = () => {
      rafHandle = null;
      if (cancelled || !isTokenValid()) return;

      let processed = 0;
      let batchWords = 0;
      while (cursor < queue.length && processed < PROGRESSIVE_BATCH_SIZE) {
        const segIdx = queue[cursor];
        const range = segmentWordRanges[segIdx];
        const segWords = range ? range.end - range.start : 0;
        if (processed > 0 && batchWords + segWords > PROGRESSIVE_BATCH_WORD_BUDGET) {
          break;
        }
        cursor++;
        const didWork = processSegment(segIdx);
        if (didWork) {
          processed++;
          batchWords += segWords;
        }
      }

      if (cursor < queue.length && !cancelled && isTokenValid()) {
        rafHandle = requestAnimationFrame(runBatch);
      }
    };

    // Wait one rAF before starting so Frame 1 paints only the visible cards;
    // runBatch then runs on Frame 2, 3, ... (2 cards per frame).
    rafHandle = requestAnimationFrame(() => {
      rafHandle = null;
      if (cancelled || !isTokenValid()) return;
      rafHandle = requestAnimationFrame(runBatch);
    });

    return cancel;
  }

  function cancelVowelsQueue() {
    vowelsBatchToken += 1;
    if (vowelsBatchCancel) {
      vowelsBatchCancel();
      vowelsBatchCancel = null;
    }
  }

  function cancelNotesQueue() {
    notesBatchToken += 1;
    if (notesBatchCancel) {
      notesBatchCancel();
      notesBatchCancel = null;
    }
  }

  function applySegmentVowels(segIdx, targetFull) {
    if (segIdx < 0 || segIdx >= segmentWordRanges.length) return false;
    if (segmentVowelState[segIdx] === targetFull) return false;
    const range = segmentWordRanges[segIdx];
    if (!range) return false;
    for (let i = range.start; i < range.end; i++) {
      const w = words[i];
      const nextText = getWordText(w, targetFull);
      if (w.el.textContent !== nextText) {
        renderWordContent(w.el, nextText);
      }
    }
    segmentVowelState[segIdx] = targetFull;
    return true;
  }

  function applyVowelMode() {
    cancelVowelsQueue();
    const token = vowelsBatchToken;
    const targetFull = state.fullVowels;

    // Read viewport geometry BEFORE any DOM writes to avoid forced synchronous layout
    const { visible, offscreen } = partitionSegmentsByViewport();

    if (activeWordIdx !== -1 && words[activeWordIdx]) {
      activeWordPreview.textContent = getWordText(words[activeWordIdx], targetFull);
    }
    if (toggleVowels) {
      toggleVowels.setAttribute("aria-pressed", String(targetFull));
      toggleVowels.textContent = targetFull ? "Vowels: Full" : "Vowels: Standard";
    }

    for (let i = 0; i < visible.length; i++) {
      applySegmentVowels(visible[i], targetFull);
    }

    const pendingOffscreen = offscreen.filter((idx) => segmentVowelState[idx] !== targetFull);
    if (pendingOffscreen.length) {
      vowelsBatchCancel = scheduleProgressiveQueue(
        pendingOffscreen,
        () => token === vowelsBatchToken,
        (segIdx) => applySegmentVowels(segIdx, targetFull)
      );
    }
  }

  function ensureFullVowels() {
    if (vowelsLoaded) return Promise.resolve();
    if (!vowelsPromise) {
      vowelsPromise = fetch("data/transcript-vowels.json")
        .then((res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          return res.json();
        })
        .then((list) => {
          if (!Array.isArray(list)) throw new Error("Invalid vowels payload");
          for (let i = 0; i < words.length && i < list.length; i++) {
            words[i].vf = list[i];
          }
          vowelsLoaded = true;
        })
        .catch((err) => {
          vowelsPromise = null;
          throw err;
        });
    }
    return vowelsPromise;
  }

  function toggleVowelsMode() {
    if (!data) return;
    const token = ++vowelsToggleToken;
    const next = !state.fullVowels;
    state.fullVowels = next;

    if (!next) {
      applyVowelMode();
      announceStatus("Standard Arabic reader enabled");
      return;
    }

    if (vowelsLoaded) {
      if (activeAlertSource === "vowels") clearAlert();
      applyVowelMode();
      announceStatus("Full Arabic vowels enabled");
      return;
    }

    if (toggleVowels) {
      toggleVowels.setAttribute("aria-pressed", "true");
    }

    ensureFullVowels()
      .then(() => {
        if (token !== vowelsToggleToken || !state.fullVowels) return;
        if (activeAlertSource === "vowels") clearAlert();
        applyVowelMode();
        announceStatus("Full Arabic vowels enabled");
      })
      .catch(() => {
        if (token !== vowelsToggleToken) return;
        state.fullVowels = false;
        applyVowelMode();
        announceAlert("Failed to load full Arabic vowels.", {
          source: "vowels",
          onRetry: () => {
            if (!state.fullVowels) toggleVowelsMode();
          },
        });
      });
  }

  function hydrateSegmentNotes(segIdx) {
    if (!notesData || segmentNotesHydrated[segIdx]) return false;
    const segNotes = notesData[segIdx];
    const targets = segmentNoteTargets[segIdx];
    segmentNotesHydrated[segIdx] = true;
    if (!segNotes || !targets) return false;

    let inserted = false;
    for (const field of ["ar"]) {
      const list = segNotes[field];
      const target = targets[field];
      if (!Array.isArray(list) || !list.length || !target) continue;

      for (let j = 0; j < list.length; j++) {
        const entry = list[j];
        const anchor = target.anchors[entry.i] ?? null;
        const note = document.createElement("span");
        note.className = "visual-note";
        note.textContent = `[${entry.v}]`;
        target.container.insertBefore(note, anchor);
        target.container.insertBefore(document.createTextNode(" "), anchor);
        inserted = true;
      }
    }
    return inserted;
  }

  function applySegmentNotesState(segIdx, targetShow) {
    const card = segmentEls[segIdx];
    if (!card) return false;
    let didWork = false;
    if (notesData && !segmentNotesHydrated[segIdx]) {
      if (hydrateSegmentNotes(segIdx)) didWork = true;
    }
    const currentlyShown = card.classList.contains("show-notes");
    if (currentlyShown !== targetShow) {
      card.classList.toggle("show-notes", targetShow);
      didWork = true;
    }
    return didWork;
  }

  function applyNotesMode() {
    cancelNotesQueue();
    const token = notesBatchToken;
    const targetShow = state.showNotes;

    // Read viewport geometry BEFORE any DOM writes to avoid forced synchronous layout
    const { visible, offscreen } = partitionSegmentsByViewport();

    document.body.classList.toggle("show-notes", targetShow);
    if (toggleNotes) {
      toggleNotes.setAttribute("aria-pressed", String(targetShow));
    }

    for (let i = 0; i < visible.length; i++) {
      applySegmentNotesState(visible[i], targetShow);
    }

    const pendingOffscreen = offscreen.filter((idx) => {
      const card = segmentEls[idx];
      if (!card) return false;
      const needsHydrate = Boolean(notesData && !segmentNotesHydrated[idx]);
      const needsToggle = card.classList.contains("show-notes") !== targetShow;
      return needsHydrate || needsToggle;
    });

    if (pendingOffscreen.length) {
      notesBatchCancel = scheduleProgressiveQueue(
        pendingOffscreen,
        () => token === notesBatchToken,
        (segIdx) => applySegmentNotesState(segIdx, targetShow)
      );
    }
  }

  function ensureVisualNotes() {
    if (notesData) return Promise.resolve();
    if (!notesPromise) {
      notesPromise = fetch("data/transcript-notes.json")
        .then((res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          return res.json();
        })
        .then((notesBySegment) => {
          if (!Array.isArray(notesBySegment)) throw new Error("Invalid notes payload");
          notesData = notesBySegment;
          for (let segIdx = 0; segIdx < notesData.length; segIdx++) {
            hydrateSegmentNotes(segIdx);
          }
        })
        .catch((err) => {
          notesPromise = null;
          throw err;
        });
    }
    return notesPromise;
  }

  function toggleNotesMode() {
    if (!data) return;
    const token = ++notesToggleToken;
    const next = !state.showNotes;
    state.showNotes = next;

    if (!next || notesData) {
      if (next && notesData && activeAlertSource === "notes") clearAlert();
      applyNotesMode();
      return;
    }

    toggleNotes.setAttribute("aria-pressed", "true");

    ensureVisualNotes()
      .then(() => {
        if (token !== notesToggleToken || !state.showNotes) return;
        if (activeAlertSource === "notes") clearAlert();
        applyNotesMode();
      })
      .catch(() => {
        if (token !== notesToggleToken) return;
        state.showNotes = false;
        applyNotesMode();
        announceAlert("Failed to load visual notes.", {
          source: "notes",
          onRetry: () => {
            if (!state.showNotes) toggleNotesMode();
          },
        });
      });
  }

  function flushSegmentState(segIdx) {
    if (segIdx < 0 || segIdx >= segmentEls.length) return;
    if (vowelsLoaded || !state.fullVowels) {
      applySegmentVowels(segIdx, state.fullVowels);
    }
    if (notesData || !state.showNotes) {
      applySegmentNotesState(segIdx, state.showNotes);
    }
  }

  function flushAllPendingSegments() {
    cancelVowelsQueue();
    cancelNotesQueue();
    for (let i = 0; i < segmentEls.length; i++) {
      flushSegmentState(i);
    }
  }

  function applyBodyClasses() {
    document.body.classList.toggle("show-notes", state.showNotes);
    toggleNotes.setAttribute("aria-pressed", String(state.showNotes));
    toggleAutoscroll.setAttribute("aria-pressed", String(state.autoScroll));
    toggleChunkMode.setAttribute("aria-pressed", String(state.singleChunk));
  }

  function cancelThemeSwitchCleanup() {
    if (themeSwitchRaf1 !== null) {
      cancelAnimationFrame(themeSwitchRaf1);
      themeSwitchRaf1 = null;
    }
    if (themeSwitchRaf2 !== null) {
      cancelAnimationFrame(themeSwitchRaf2);
      themeSwitchRaf2 = null;
    }
  }

  function applyTheme({ suppressTransitions = false } = {}) {
    const root = document.documentElement;
    if (suppressTransitions) {
      cancelThemeSwitchCleanup();
      root.classList.add("theme-switching");
    }

    const mode = THEMES[state.themeIdx];
    if (mode === "auto") {
      root.removeAttribute("data-theme");
      toggleTheme.textContent = "Theme: Auto";
    } else if (mode === "light") {
      root.setAttribute("data-theme", "light");
      toggleTheme.textContent = "Theme: Light";
    } else {
      root.setAttribute("data-theme", "dark");
      toggleTheme.textContent = "Theme: Dark";
    }

    if (suppressTransitions) {
      if (typeof requestAnimationFrame === "function") {
        themeSwitchRaf1 = requestAnimationFrame(() => {
          themeSwitchRaf1 = null;
          themeSwitchRaf2 = requestAnimationFrame(() => {
            themeSwitchRaf2 = null;
            root.classList.remove("theme-switching");
          });
        });
      } else {
        root.classList.remove("theme-switching");
      }
    }
  }

  function setSpeedByIndex(idx) {
    const clamped = Math.max(0, Math.min(SPEEDS.length - 1, idx));
    state.speedIdx = clamped;
    const rate = SPEEDS[state.speedIdx];
    audio.defaultPlaybackRate = rate;
    audio.playbackRate = rate;
    btnSpeed.textContent = `${rate}×`;
    btnSpeed.setAttribute("aria-label", `Playback speed ${rate}x`);
    announceStatus(`Playback speed ${rate}x`);
  }

  function renderAnnotatedParagraph(items, tagLabel, cssClass, lang) {
    const p = document.createElement("p");
    p.className = `translation-block ${cssClass}`;
    p.lang = lang;
    p.dir = "ltr";

    const tag = document.createElement("span");
    tag.className = "lang-tag";
    tag.textContent = tagLabel;
    p.appendChild(tag);

    const anchors = [];
    for (const item of items) {
      if (item.t === "n") continue;
      const textNode = document.createTextNode(item.v + " ");
      p.appendChild(textNode);
      anchors.push(textNode);
    }
    return { el: p, anchors };
  }

  function renderTranscript(transcript) {
    cancelVowelsQueue();
    cancelNotesQueue();
    vowelsToggleToken += 1;
    notesToggleToken += 1;
    data = transcript;
    words = [];
    segmentEls = [];
    segmentWordRanges = [];
    segmentVowelState = [];
    segmentNoteTargets = [];
    segmentNotesHydrated = [];
    chunkPillEls = [];
    segmentPlayBtns = [];
    segmentLoopBtns = [];
    segmentQuoteLoopBtns = [];
    segmentQuotes = [];
    vowelsPromise = null;
    vowelsLoaded = false;
    notesPromise = null;
    notesData = null;

    audio.src = data.audio_src;
    seekSlider.max = String(data.duration);
    timeTotal.textContent = formatTime(data.duration);

    const segFrag = document.createDocumentFragment();
    const navFrag = document.createDocumentFragment();

    data.segments.forEach((seg, segIdx) => {
      // Chunk nav pill
      const pill = document.createElement("button");
      pill.type = "button";
      pill.className = "chunk-pill";
      pill.textContent = seg.ts;
      pill.setAttribute("aria-label", `Jump to chunk ${segIdx + 1} at ${seg.ts}`);
      pill.addEventListener("click", () => playChunk(segIdx, true));
      navFrag.appendChild(pill);
      chunkPillEls.push(pill);

      // Segment card
      const card = document.createElement("article");
      card.className = "segment-card";
      card.id = `chunk-${segIdx}`;

      const header = document.createElement("div");
      header.className = "segment-header";
      header.lang = "en";

      const meta = document.createElement("div");
      meta.className = "segment-meta";

      const playChunkBtn = document.createElement("button");
      playChunkBtn.type = "button";
      playChunkBtn.className = "segment-play-btn";
      playChunkBtn.setAttribute("aria-pressed", "false");
      playChunkBtn.setAttribute("aria-label", `Play chunk ${segIdx + 1} starting at ${seg.ts}`);
      playChunkBtn.innerHTML =
        `<svg class="segment-play-icon" aria-hidden="true" viewBox="0 0 24 24" width="15" height="15" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>` +
        `<svg class="segment-pause-icon is-hidden" aria-hidden="true" viewBox="0 0 24 24" width="15" height="15" fill="currentColor" hidden><path d="M6 19h4V5H6zm8-14v14h4V5z"/></svg>` +
        `<span>${seg.ts}</span>`;
      playChunkBtn.addEventListener("click", () => {
        if (isChunkPlaying(segIdx)) {
          audio.pause();
        } else {
          playChunk(segIdx, true);
        }
      });
      segmentPlayBtns.push({
        btn: playChunkBtn,
        playIcon: playChunkBtn.querySelector(".segment-play-icon"),
        pauseIcon: playChunkBtn.querySelector(".segment-pause-icon"),
        segIdx,
        ts: seg.ts,
      });

      const durSpan = document.createElement("span");
      durSpan.className = "segment-duration";
      durSpan.textContent = `Chunk ${segIdx + 1} · ${Math.max(1, Math.round(seg.e - seg.s))}s`;

      meta.appendChild(playChunkBtn);
      meta.appendChild(durSpan);

      const actions = document.createElement("div");
      actions.className = "segment-actions";

      const loopChunkBtn = document.createElement("button");
      loopChunkBtn.type = "button";
      loopChunkBtn.className = "segment-loop-btn";
      loopChunkBtn.setAttribute("aria-pressed", "false");
      loopChunkBtn.setAttribute("aria-label", `Endlessly loop chunk ${segIdx + 1}`);
      loopChunkBtn.innerHTML = `<span aria-hidden="true">↻</span><span>Loop</span>`;
      loopChunkBtn.addEventListener("click", () => loopChunkAt(segIdx));
      actions.appendChild(loopChunkBtn);
      segmentLoopBtns.push(loopChunkBtn);

      // Build Arabic block first so we know exact quote word ranges for this chunk
      const arBlock = document.createElement("p");
      arBlock.className = "arabic-block";
      arBlock.lang = "ar";
      arBlock.dir = "rtl";

      const arAnchors = [];
      const quotesInSeg = [];
      let inQuote = false;
      let currentQuoteStart = null;
      const segWordStart = words.length;

      for (const item of seg.ar) {
        if (item.t === "n") {
          continue;
        } else if (item.t === "p") {
          const punct = document.createElement("span");
          punct.className = "sep-punct";
          punct.textContent = item.v;
          arBlock.appendChild(punct);
          arBlock.appendChild(document.createTextNode(" "));
          arAnchors.push(punct);
        } else {
          const wordIndex = words.length;
          const startsQuote = item.v.includes("«");
          const endsQuote = item.v.includes("»");
          if (startsQuote) {
            inQuote = true;
            currentQuoteStart = wordIndex;
          }

          const span = document.createElement("span");
          span.className = inQuote ? "word is-quote" : "word";
          renderWordContent(span, item.v);
          span.dataset.widx = String(wordIndex);
          span.addEventListener("click", () => handleWordClick(wordIndex));
          arBlock.appendChild(span);
          arBlock.appendChild(document.createTextNode(" "));
          arAnchors.push(span);
          words.push({
            idx: wordIndex,
            segIdx,
            s: item.s,
            e: item.e,
            v: item.v,
            vf: item.vf || null,
            el: span,
          });
          if (endsQuote) {
            if (currentQuoteStart !== null) {
              quotesInSeg.push({ startIdx: currentQuoteStart, endIdx: wordIndex, segIdx });
              currentQuoteStart = null;
            }
            inQuote = false;
          }
        }
      }

      if (currentQuoteStart !== null && words.length > 0) {
        quotesInSeg.push({ startIdx: currentQuoteStart, endIdx: words.length - 1, segIdx });
      }
      segmentQuotes.push(quotesInSeg);

      if (quotesInSeg.length > 0) {
        const quoteBtn = document.createElement("button");
        quoteBtn.type = "button";
        quoteBtn.className = "segment-loop-btn";
        quoteBtn.setAttribute("aria-pressed", "false");
        const qLabel = quotesInSeg.length > 1 ? `Loop quote (${quotesInSeg.length})` : "Loop quote";
        quoteBtn.setAttribute("aria-label", `Loop Quran or Hadith quote in chunk ${segIdx + 1}`);
        quoteBtn.innerHTML = `<span aria-hidden="true">«↻»</span><span>${qLabel}</span>`;
        quoteBtn.addEventListener("click", () => loopQuoteInChunk(segIdx));
        actions.appendChild(quoteBtn);
        segmentQuoteLoopBtns.push(quoteBtn);
      } else {
        segmentQuoteLoopBtns.push(null);
      }

      const ytLink = document.createElement("a");
      ytLink.className = "yt-jump";
      ytLink.href = `${data.source_youtube_url}&t=${Math.floor(seg.s)}s`;
      ytLink.target = "_blank";
      ytLink.rel = "noopener noreferrer";
      ytLink.textContent = "Video ↗";
      ytLink.setAttribute("aria-label", `Open YouTube video at ${seg.ts}`);
      actions.appendChild(ytLink);

      header.appendChild(meta);
      header.appendChild(actions);
      card.appendChild(header);
      card.appendChild(arBlock);

      segmentNoteTargets.push({
        ar: { container: arBlock, anchors: arAnchors },
      });
      segmentWordRanges.push({ start: segWordStart, end: words.length });
      segmentVowelState.push(false);
      segmentNotesHydrated.push(false);

      segFrag.appendChild(card);
      segmentEls.push(card);
    });

    chunkNav.replaceChildren(navFrag);
    segmentsContainer.replaceChildren(segFrag);
    setActiveSegment(0, false, false);
    updateLoopVisuals();
    syncPlaybackControls();
    setupMediaSession();
    clearAlert();
    announceStatus(`Transcript loaded, ${data.segments.length} chunks ready`);
  }

  function findWordIndexAtTime(t) {
    let lo = 0;
    let hi = words.length - 1;
    let best = -1;

    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (words[mid].s <= t) {
        best = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }

    if (best === -1) return -1;
    const w = words[best];
    if (t <= w.e + 0.04) return best;

    const next = words[best + 1];
    if (next && next.segIdx === w.segIdx && t < next.s && (next.s - w.e) < 0.45) {
      return best;
    }
    return -1;
  }

  function findSegmentAtTime(t) {
    if (!data) return 0;
    const segs = data.segments;
    for (let i = segs.length - 1; i >= 0; i--) {
      if (t >= segs[i].s - 0.15) return i;
    }
    return 0;
  }

  function setActiveSegment(segIdx, shouldScroll, syncLoopVisuals = true) {
    if (segIdx < 0 || segIdx >= segmentEls.length) return;
    flushSegmentState(segIdx);
    if (activeSegIdx !== segIdx || !segmentEls[segIdx].classList.contains("is-active")) {
      segmentEls.forEach((el, i) => el.classList.toggle("is-active", i === segIdx));
      chunkPillEls.forEach((el, i) => el.classList.toggle("is-active", i === segIdx));
      activeSegIdx = segIdx;
      activeChunkBadge.textContent = `Chunk ${segIdx + 1} / ${data.segments.length}`;

      if (isPinnedElement(stickyControls)) {
        chunkPillEls[segIdx]?.scrollIntoView({ behavior: scrollBehavior(), block: "nearest", inline: "center" });
      }

      if (shouldScroll && state.autoScroll) {
        segmentEls[segIdx].scrollIntoView({ behavior: scrollBehavior(), block: "center" });
      }
      if (syncLoopVisuals && state.loopChunk && !state.loopRange) {
        updateLoopVisuals();
      }
      syncPlaybackControls();
    }
  }

  function isPinnedElement(el) {
    if (!el) return false;
    const pos = getComputedStyle(el).position;
    return pos === "sticky" || pos === "fixed";
  }

  function updateSpokenStyling(wordIdx, segIdx) {
    const prevWord = activeWordIdx !== -1 ? words[activeWordIdx] : null;
    const nextWord = wordIdx !== -1 ? words[wordIdx] : null;
    let shouldScrollWord = false;

    if (nextWord && state.autoScroll && !audio.paused) {
      const rect = nextWord.el.getBoundingClientRect();
      const vh = window.innerHeight;
      const stickyPinned = isPinnedElement(stickyControls);
      const dockPinned = isPinnedElement(playerDock);
      const topClear = stickyPinned
        ? Math.max(14, stickyControls.getBoundingClientRect().bottom + 14)
        : 14;
      const dockTop = dockPinned ? playerDock.getBoundingClientRect().top : vh;
      const bottomClear = dockPinned && dockTop > 0 ? dockTop - 14 : vh - 14;
      shouldScrollWord = rect.top < topClear || rect.bottom > bottomClear;
    }

    if (prevWord) {
      prevWord.el.classList.remove("is-active");
    }
    activeWordIdx = wordIdx;
    if (nextWord) {
      nextWord.el.classList.add("is-active");
      activeWordPreview.textContent = getWordText(nextWord);
      if (shouldScrollWord) {
        nextWord.el.scrollIntoView({ behavior: scrollBehavior(), block: "center" });
      }
    }
  }

  function wrapLoop(bounds) {
    const now = performance.now();
    if (now - lastLoopWrapAt > 250) {
      state.loopCount += 1;
      lastLoopWrapAt = now;
      loopBarCount.textContent = `×${state.loopCount}`;
    }
    audio.currentTime = bounds.start;
    if (audio.paused) {
      safePlay();
    }
  }

  function syncUI() {
    if (!data) return;
    if (pendingSeekTarget !== null || audioLoadFailed || audio.error) {
      return;
    }
    const t = audio.currentTime;

    // Handle endless loop (word range takes priority over chunk loop) or single-chunk stop
    if (!audio.paused) {
      const loopBounds = getActiveLoopBounds();
      if (loopBounds) {
        if (t >= loopBounds.end) {
          wrapLoop(loopBounds);
          return;
        }
      } else if (state.singleChunk && state.targetChunkEnd !== null && t >= state.targetChunkEnd) {
        audio.pause();
        state.targetChunkEnd = null;
        return;
      }
    }

    if (!isSeeking) {
      const sliderVal = audio.paused || audio.ended
        ? String(t)
        : String(Math.round(t * 4) / 4);
      if (sliderVal !== lastSliderVal) {
        lastSliderVal = sliderVal;
        seekSlider.value = sliderVal;
      }
    }
    const timeText = formatTime(t);
    if (timeText !== lastTimeText) {
      lastTimeText = timeText;
      timeCurrent.textContent = timeText;
    }

    const wIdx = findWordIndexAtTime(t);
    const segIdx = wIdx !== -1 ? words[wIdx].segIdx : findSegmentAtTime(t);

    if (segIdx !== activeSegIdx) {
      setActiveSegment(segIdx, !audio.paused);
    }
    if (wIdx !== activeWordIdx) {
      updateSpokenStyling(wIdx, segIdx);
    }
  }

  function startRafLoop() {
    if (rafId !== null) return;
    const tick = () => {
      syncUI();
      if (!audio.paused && !audio.ended) {
        rafId = requestAnimationFrame(tick);
      } else {
        rafId = null;
      }
    };
    rafId = requestAnimationFrame(tick);
  }

  function stopRafLoop() {
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
  }

  function getAudioErrorMessage(err) {
    if (err && err.name === "NotAllowedError") {
      return "Playback was blocked by your browser. Tap Retry or Play to start audio.";
    }
    const mediaCode = audio.error ? audio.error.code : null;
    if (mediaCode === 1) {
      return "Audio loading was interrupted. Tap Retry to try again.";
    }
    if (mediaCode === 2) {
      return "Network error while loading audio. Check your connection and retry.";
    }
    if (mediaCode === 3) {
      return "Audio could not be decoded. Tap Retry to reload.";
    }
    if (mediaCode === 4 || (err && err.name === "NotSupportedError")) {
      return "Audio failed to load. Check your connection and retry.";
    }
    return "Audio playback failed. Check your connection and retry.";
  }

  function clearPendingSeek() {
    if (pendingSeekHandler) {
      audio.removeEventListener("loadedmetadata", pendingSeekHandler);
      pendingSeekHandler = null;
    }
    if (pendingSeekedHandler) {
      audio.removeEventListener("seeked", pendingSeekedHandler);
      pendingSeekedHandler = null;
    }
    pendingSeekTarget = null;
    pendingSeekToken += 1;
  }

  function handleAudioError(err) {
    if (err && err.name === "AbortError") return;

    const retryTarget = pendingSeekTarget !== null
      ? pendingSeekTarget
      : (lastRequestedSeekSec !== null ? lastRequestedSeekSec : audio.currentTime);

    audioLoadFailed = true;
    clearPendingSeek();
    stopRafLoop();
    updatePlayButton();

    const now = performance.now();
    if (now - lastAudioErrorAt < 300 && playerAlert && !playerAlert.hidden && activeAlertSource === "audio") {
      return;
    }
    lastAudioErrorAt = now;

    const message = getAudioErrorMessage(err);
    announceAlert(message, {
      source: "audio",
      onRetry: () => {
        audioLoadFailed = false;
        audio.load();
        if (Number.isFinite(retryTarget) && retryTarget > 0) {
          seekTo(retryTarget, true);
        } else {
          safePlay();
        }
      },
    });
  }

  function safePlay(onResolved) {
    audioLoadFailed = false;
    let playPromise;
    try {
      playPromise = audio.play();
    } catch (err) {
      handleAudioError(err);
      return;
    }
    if (playPromise && typeof playPromise.then === "function") {
      playPromise.then(
        () => {
          if (typeof onResolved === "function") onResolved();
        },
        (err) => {
          if (err && err.name === "AbortError") return;
          handleAudioError(err);
        }
      );
    } else if (typeof onResolved === "function") {
      onResolved();
    }
  }

  function seekTo(targetSec, autoplay) {
    const clamped = Math.max(0, targetSec);
    lastRequestedSeekSec = clamped;
    clearPendingSeek();
    const token = pendingSeekToken;
    if (audioLoadFailed || audio.error) {
      audioLoadFailed = false;
      audio.load();
    }
    if (audio.readyState >= 1) {
      pendingSeekTarget = null;
      audio.currentTime = clamped;
      syncUI();
      if (autoplay) safePlay();
      return;
    }
    pendingSeekTarget = clamped;
    const completeSeek = () => {
      if (token !== pendingSeekToken) return;
      if (pendingSeekedHandler) {
        audio.removeEventListener("seeked", pendingSeekedHandler);
        pendingSeekedHandler = null;
      }
      pendingSeekTarget = null;
      syncUI();
    };
    const applySeek = () => {
      if (token !== pendingSeekToken) return;
      pendingSeekHandler = null;
      if (pendingSeekedHandler) {
        audio.removeEventListener("seeked", pendingSeekedHandler);
        pendingSeekedHandler = null;
      }
      const onSeeked = () => {
        completeSeek();
      };
      pendingSeekedHandler = onSeeked;
      audio.addEventListener("seeked", onSeeked, { once: true });
      audio.currentTime = clamped;
      if (!audio.seeking && Math.abs(audio.currentTime - clamped) <= 0.35) {
        completeSeek();
      }
    };
    pendingSeekHandler = applySeek;
    audio.addEventListener("loadedmetadata", applySeek, { once: true });
    if (autoplay) {
      // Trigger play synchronously inside user gesture for iOS Safari
      safePlay(() => {
        if (token !== pendingSeekToken) return;
        if (Math.abs(audio.currentTime - clamped) > 0.35) {
          if (!audio.seeking) {
            applySeek();
          }
        } else if (pendingSeekTarget !== null && !audio.seeking) {
          completeSeek();
        }
      });
    } else if (audio.networkState !== HTMLMediaElement.NETWORK_LOADING) {
      audio.load();
    }
  }

  function playChunk(segIdx, autoplay) {
    if (!data) return;
    const clamped = Math.max(0, Math.min(data.segments.length - 1, segIdx));
    const seg = data.segments[clamped];

    if (state.loopRange) {
      state.loopRange = null;
      state.activeQuoteLoop = null;
    }
    if (state.loopChunk) {
      state.loopCount = 1;
      lastLoopWrapAt = 0;
    }

    state.targetChunkEnd = state.singleChunk && !state.loopChunk ? seg.e + 0.15 : null;
    flushSegmentState(clamped);
    setActiveSegment(clamped, true, false);
    updateLoopVisuals();
    seekTo(seg.s, autoplay);
  }

  function handleWordClick(wordIdx) {
    if (state.pickMode === "start") {
      state.pickStartIdx = wordIdx;
      state.pickMode = "end";
      updateLoopVisuals();
      announceStatus("Start word set. Now tap the end word to loop.");
      return;
    }
    if (state.pickMode === "end") {
      setWordRangeLoop(state.pickStartIdx, wordIdx);
      return;
    }
    jumpToWord(wordIdx);
  }

  function jumpToWord(wordIdx) {
    const w = words[wordIdx];
    if (!w) return;

    // If tapping outside an active custom word-range loop, exit that range loop naturally
    if (state.loopRange && (wordIdx < state.loopRange.startIdx || wordIdx > state.loopRange.endIdx)) {
      state.loopRange = null;
      state.activeQuoteLoop = null;
      updateLoopVisuals();
    }

    const seg = data.segments[w.segIdx];
    state.targetChunkEnd = state.singleChunk && !state.loopChunk && !state.loopRange ? seg.e + 0.15 : null;
    setActiveSegment(w.segIdx, false);
    updateSpokenStyling(wordIdx, w.segIdx);
    seekTo(w.s, true);
  }

  function togglePlay() {
    if (audio.paused || audio.ended) {
      let seekTarget = null;
      const loopBounds = getActiveLoopBounds();
      if (loopBounds) {
        if (audio.currentTime < loopBounds.start - 0.05 || audio.currentTime >= loopBounds.end) {
          seekTarget = loopBounds.start;
        }
        state.targetChunkEnd = null;
      } else if (state.singleChunk && data) {
        const seg = data.segments[activeSegIdx];
        if (audio.currentTime >= seg.e) {
          seekTarget = seg.s;
        }
        state.targetChunkEnd = seg.e + 0.15;
      } else {
        state.targetChunkEnd = null;
      }
      if (seekTarget !== null) {
        seekTo(seekTarget, true);
      } else {
        if (audioLoadFailed || audio.error) {
          audioLoadFailed = false;
          audio.load();
        }
        safePlay();
      }
    } else {
      audio.pause();
    }
  }

  function seekRelative(deltaSec) {
    const dur = getAudioDuration();
    const baseTime = pendingSeekTarget !== null ? pendingSeekTarget : audio.currentTime;
    const target = Math.max(0, Math.min(dur || Infinity, baseTime + deltaSec));
    seekTo(target, !audio.paused);
  }

  function toggleShortcutsDialog() {
    if (!shortcutsDialog) return;
    if (shortcutsDialog.open) {
      shortcutsDialog.close();
    } else {
      shortcutsDialog.showModal();
      if (shortcutsBody) shortcutsBody.scrollTop = 0;
    }
  }

  function isChunkPlaying(segIdx) {
    return activeSegIdx === segIdx && !audio.paused && !audio.ended && !state.loopRange;
  }

  function syncPlayPauseControl(btn, playIcon, pauseIcon, { playing, playLabel, pauseLabel, togglePressed = true }) {
    if (!btn) return;
    if (playIcon) {
      playIcon.toggleAttribute("hidden", playing);
      playIcon.classList.toggle("is-hidden", playing);
      playIcon.hidden = playing;
    }
    if (pauseIcon) {
      pauseIcon.toggleAttribute("hidden", !playing);
      pauseIcon.classList.toggle("is-hidden", !playing);
      pauseIcon.hidden = !playing;
    }
    const nextLabel = playing ? pauseLabel : playLabel;
    if (btn.getAttribute("aria-label") !== nextLabel) {
      btn.setAttribute("aria-label", nextLabel);
    }
    if (togglePressed) {
      const nextPressed = String(playing);
      if (btn.getAttribute("aria-pressed") !== nextPressed) {
        btn.setAttribute("aria-pressed", nextPressed);
      }
    }
  }

  function syncPlaybackControls() {
    const playing = !audio.paused && !audio.ended;
    syncPlayPauseControl(btnPlayPause, iconPlay, iconPause, {
      playing,
      playLabel: "Play audio",
      pauseLabel: "Pause audio",
      togglePressed: false,
    });

    for (let i = 0; i < segmentPlayBtns.length; i++) {
      const entry = segmentPlayBtns[i];
      syncPlayPauseControl(entry.btn, entry.playIcon, entry.pauseIcon, {
        playing: isChunkPlaying(i),
        playLabel: `Play chunk ${i + 1} starting at ${entry.ts}`,
        pauseLabel: `Pause chunk ${i + 1} at ${entry.ts}`,
        togglePressed: true,
      });
    }
  }

  function updatePlayButton() {
    const playing = !audio.paused && !audio.ended;
    syncPlaybackControls();
    if ("mediaSession" in navigator) {
      navigator.mediaSession.playbackState = playing ? "playing" : "paused";
    }
  }

  function setupMediaSession() {
    if (!("mediaSession" in navigator) || !data) return;
    navigator.mediaSession.metadata = new MediaMetadata({
      title: `${data.title_ar} — ${data.part_label}`,
      artist: data.speaker_ar,
      album: "شرح الأربعين النووية",
    });
    navigator.mediaSession.setActionHandler("play", () => safePlay());
    navigator.mediaSession.setActionHandler("pause", () => audio.pause());
    navigator.mediaSession.setActionHandler("seekbackward", () => seekRelative(-5));
    navigator.mediaSession.setActionHandler("seekforward", () => seekRelative(5));
    navigator.mediaSession.setActionHandler("previoustrack", () => playChunk(activeSegIdx - 1, true));
    navigator.mediaSession.setActionHandler("nexttrack", () => playChunk(activeSegIdx + 1, true));
  }

  // Audio events
  audio.addEventListener("play", () => {
    updatePlayButton();
    startRafLoop();
  });
  audio.addEventListener("pause", () => {
    updatePlayButton();
    stopRafLoop();
    if (!audioLoadFailed && !audio.error) {
      syncUI();
    }
  });
  audio.addEventListener("error", () => {
    handleAudioError();
  });
  audio.addEventListener("playing", () => {
    audioLoadFailed = false;
    if (activeAlertSource === "audio") clearAlert();
  });
  audio.addEventListener("canplay", () => {
    audioLoadFailed = false;
    if (activeAlertSource === "audio") clearAlert();
  });
  audio.addEventListener("ended", () => {
    const loopBounds = getActiveLoopBounds();
    if (loopBounds) {
      wrapLoop(loopBounds);
      return;
    }
    updatePlayButton();
    stopRafLoop();
    syncUI();
  });
  audio.addEventListener("loadedmetadata", () => {
    audio.playbackRate = SPEEDS[state.speedIdx];
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      seekSlider.max = String(audio.duration);
      timeTotal.textContent = formatTime(audio.duration);
    }
  });
  audio.addEventListener("seeked", syncUI);
  audio.addEventListener("timeupdate", syncUI);

  // Scrubber
  seekSlider.addEventListener("pointerdown", () => { isSeeking = true; });
  seekSlider.addEventListener("pointerup", () => {
    isSeeking = false;
    lastSliderVal = "";
  });
  seekSlider.addEventListener("pointercancel", () => {
    isSeeking = false;
    lastSliderVal = "";
    syncUI();
  });
  seekSlider.addEventListener("input", () => {
    isSeeking = true;
    const t = parseFloat(seekSlider.value);
    const timeText = formatTime(t);
    if (timeText !== lastTimeText) {
      lastTimeText = timeText;
      timeCurrent.textContent = timeText;
    }
    if (audio.readyState >= 1) {
      audio.currentTime = t;
      syncUI();
    }
  });
  seekSlider.addEventListener("change", () => {
    isSeeking = false;
    lastSliderVal = "";
    const t = parseFloat(seekSlider.value);
    if (audio.readyState < 1) {
      const timeText = formatTime(t);
      if (timeText !== lastTimeText) {
        lastTimeText = timeText;
        timeCurrent.textContent = timeText;
      }
      seekTo(t, !audio.paused);
    } else {
      syncUI();
    }
  });

  // Transport controls
  btnPlayPause.addEventListener("click", togglePlay);
  btnPrevChunk.addEventListener("click", () => playChunk(activeSegIdx - 1, !audio.paused));
  btnNextChunk.addEventListener("click", () => playChunk(activeSegIdx + 1, !audio.paused));
  btnBack5.addEventListener("click", () => seekRelative(-5));
  btnFwd5.addEventListener("click", () => seekRelative(5));
  btnSpeed.addEventListener("click", () => setSpeedByIndex((state.speedIdx + 1) % SPEEDS.length));

  // Loop bar buttons
  btnLoopRepick.addEventListener("click", startWordRangePick);
  btnLoopClear.addEventListener("click", () => clearAllLoops());

  // Alert banner buttons
  if (btnAlertRetry) {
    btnAlertRetry.addEventListener("click", () => {
      const retryCb = activeAlertRetry;
      clearAlert();
      if (retryCb) retryCb();
    });
  }
  if (btnAlertDismiss) {
    btnAlertDismiss.addEventListener("click", () => clearAlert());
  }

  // Display & mode toggles
  toggleVowels.addEventListener("click", toggleVowelsMode);
  toggleNotes.addEventListener("click", toggleNotesMode);
  toggleAutoscroll.addEventListener("click", () => { state.autoScroll = !state.autoScroll; applyBodyClasses(); });
  toggleChunkMode.addEventListener("click", () => {
    state.singleChunk = !state.singleChunk;
    if (state.singleChunk && data) {
      clearAllLoops(true);
      state.targetChunkEnd = data.segments[activeSegIdx].e + 0.15;
    } else {
      state.targetChunkEnd = null;
    }
    applyBodyClasses();
  });
  toggleLoop.addEventListener("click", () => {
    if (state.loopChunk && !state.loopRange) {
      clearAllLoops();
    } else {
      loopChunkAt(activeSegIdx);
    }
  });
  toggleLoopRange.addEventListener("click", () => {
    if (state.pickMode !== "idle") {
      clearAllLoops();
    } else {
      startWordRangePick();
    }
  });
  toggleTheme.addEventListener("click", () => {
    state.themeIdx = (state.themeIdx + 1) % THEMES.length;
    applyTheme({ suppressTransitions: true });
  });
  btnShortcuts.addEventListener("click", toggleShortcutsDialog);
  btnCloseShortcuts.addEventListener("click", () => shortcutsDialog.close());
  shortcutsDialog.addEventListener("click", (e) => {
    if (e.target === shortcutsDialog) shortcutsDialog.close();
  });

  function shouldAllowHorizontalArrowScroll(el) {
    if (!el || el === document.body || el === document.documentElement) return false;
    let cur = el;
    while (cur && cur !== document.body && cur !== document.documentElement) {
      const style = getComputedStyle(cur);
      const isScrollableX = style.overflowX === "auto" || style.overflowX === "scroll";
      if (isScrollableX && cur.scrollWidth > cur.clientWidth) return true;
      if (
        cur === el &&
        cur.getAttribute("tabindex") === "0" &&
        (isScrollableX || cur.getAttribute("role") === "region")
      ) {
        return true;
      }
      cur = cur.parentElement;
    }
    return false;
  }

  // Standard YouTube & media player keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const activeEl = document.activeElement;
    const tag = activeEl?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    const inTablist = Boolean(
      activeEl?.matches?.('[role="tab"]') || activeEl?.closest?.('[role="tablist"]')
    );

    if (e.key === "Escape") {
      if (shortcutsDialog.open) {
        shortcutsDialog.close();
      } else if (state.pickMode !== "idle" || state.loopRange || state.loopChunk) {
        clearAllLoops();
      }
      return;
    }

    if (e.key === "?" || (e.key === "/" && e.shiftKey)) {
      e.preventDefault();
      toggleShortcutsDialog();
      return;
    }

    if (shortcutsDialog.open) return;

    const key = e.key.toLowerCase();

    if ((e.code === "Space" && tag !== "BUTTON") || key === "k") {
      e.preventDefault();
      togglePlay();
    } else if (e.key === "ArrowLeft") {
      if (inTablist || shouldAllowHorizontalArrowScroll(activeEl)) return;
      e.preventDefault();
      seekRelative(-5);
    } else if (e.key === "ArrowRight") {
      if (inTablist || shouldAllowHorizontalArrowScroll(activeEl)) return;
      e.preventDefault();
      seekRelative(5);
    } else if (key === "j") {
      e.preventDefault();
      seekRelative(-10);
    } else if (key === "l") {
      e.preventDefault();
      seekRelative(10);
    } else if (e.key === "<" || (e.key === "," && e.shiftKey)) {
      e.preventDefault();
      setSpeedByIndex(state.speedIdx - 1);
    } else if (e.key === ">" || (e.key === "." && e.shiftKey)) {
      e.preventDefault();
      setSpeedByIndex(state.speedIdx + 1);
    } else if (key === "m") {
      e.preventDefault();
      audio.muted = !audio.muted;
      announceStatus(audio.muted ? "Muted" : "Unmuted");
    } else if (e.key >= "0" && e.key <= "9") {
      const dur = getAudioDuration();
      if (dur > 0) {
        e.preventDefault();
        const pct = Number(e.key) / 10;
        seekTo(dur * pct, !audio.paused);
      }
    } else if (key === "p" || e.key === "[") {
      e.preventDefault();
      playChunk(activeSegIdx - 1, !audio.paused);
    } else if (key === "n" || e.key === "]") {
      e.preventDefault();
      playChunk(activeSegIdx + 1, !audio.paused);
    } else if (key === "r") {
      e.preventDefault();
      if (state.loopChunk && !state.loopRange) {
        clearAllLoops();
      } else {
        loopChunkAt(activeSegIdx);
      }
    } else if (key === "a") {
      e.preventDefault();
      if (state.pickMode !== "idle") {
        clearAllLoops();
      } else {
        startWordRangePick();
      }
    } else if (key === "q") {
      e.preventDefault();
      loopQuoteInChunk(activeSegIdx);
    } else if (key === "v") {
      e.preventDefault();
      toggleVowelsMode();
    }
  });

  function loadTranscript() {
    cancelVowelsQueue();
    cancelNotesQueue();
    vowelsToggleToken += 1;
    notesToggleToken += 1;
    const token = ++transcriptLoadToken;
    const transcriptRoot = document.getElementById("transcript-root");
    const focusWasInSegments = Boolean(
      document.activeElement && segmentsContainer.contains(document.activeElement)
    );
    if (focusWasInSegments && transcriptRoot && transcriptRoot.isConnected) {
      transcriptRoot.focus({ preventScroll: true });
    }

    function shouldRestoreFocus() {
      if (!focusWasInSegments) return false;
      const active = document.activeElement;
      return (
        !active ||
        active === document.body ||
        active === document.documentElement ||
        active === transcriptRoot
      );
    }

    const loadingDiv = document.createElement("div");
    loadingDiv.className = "loading-state";
    loadingDiv.lang = "en";
    loadingDiv.textContent = "Loading transcript…";
    segmentsContainer.replaceChildren(loadingDiv);

    return fetch("data/transcript.json")
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((transcript) => {
        if (token !== transcriptLoadToken) return;
        renderTranscript(transcript);
        if (shouldRestoreFocus()) {
          const firstPlayBtn = Array.from(
            segmentsContainer.querySelectorAll(".segment-play-btn")
          ).find((btn) => isVisibleFocusable(btn));
          if (firstPlayBtn) {
            firstPlayBtn.focus();
          } else if (transcriptRoot && transcriptRoot.isConnected) {
            transcriptRoot.focus({ preventScroll: true });
          }
        }
      })
      .catch((err) => {
        if (token !== transcriptLoadToken) return;
        const detail = err && err.message ? err.message : "Network error";
        const errorMsg = `Failed to load transcript (${detail}).`;

        const errorBox = document.createElement("div");
        errorBox.className = "loading-state transcript-error";
        errorBox.lang = "en";

        const msgP = document.createElement("p");
        msgP.className = "transcript-error-text";
        msgP.textContent = errorMsg;

        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.className = "chip transcript-retry-btn";
        retryBtn.textContent = "Retry";
        retryBtn.addEventListener("click", () => {
          clearAlert();
          loadTranscript();
        });

        errorBox.appendChild(msgP);
        errorBox.appendChild(retryBtn);
        segmentsContainer.replaceChildren(errorBox);

        announceAlert(`${errorMsg} Check your connection and retry.`, {
          source: "transcript",
          onRetry: () => loadTranscript(),
        });

        if (shouldRestoreFocus()) {
          if (isVisibleFocusable(retryBtn)) {
            retryBtn.focus();
          } else if (transcriptRoot && transcriptRoot.isConnected) {
            transcriptRoot.focus({ preventScroll: true });
          }
        }
      });
  }

  // Initialize
  applyBodyClasses();
  applyTheme();
  updateLoopVisuals();

  if (typeof ResizeObserver === "function") {
    const chromeResizeObserver = new ResizeObserver(scheduleChromeOffsetSync);
    if (stickyControls) chromeResizeObserver.observe(stickyControls);
    if (playerDock) chromeResizeObserver.observe(playerDock);
  }
  window.addEventListener("resize", scheduleChromeOffsetSync, { passive: true });
  window.addEventListener("beforeprint", flushAllPendingSegments);
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", scheduleChromeOffsetSync, { passive: true });
  }

  if (chunkNav) {
    chunkNav.addEventListener("focusin", (e) => {
      const pill = e.target && e.target.closest ? e.target.closest(".chunk-pill") : null;
      if (!pill || chunkNav.scrollWidth <= chunkNav.clientWidth) return;
      pill.scrollIntoView({ inline: "nearest", block: "nearest" });
    });
  }

  loadTranscript();
})();
