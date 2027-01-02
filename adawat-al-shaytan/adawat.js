(() => {
  const audioEl = document.getElementById('audio-el');
  const container = document.getElementById('passages-container');
  const chunkNav = document.getElementById('chunk-nav');
  const auditBody = document.getElementById('audit-body');
  const refsSection = document.getElementById('refs-section');
  const refsBody = document.getElementById('refs-body');

  const btnPlay = document.getElementById('btn-play');
  const btnPrev = document.getElementById('btn-prev');
  const btnNext = document.getElementById('btn-next');
  const btnBack10 = document.getElementById('btn-back10');
  const btnFwd10 = document.getElementById('btn-fwd10');
  const btnSpeed = document.getElementById('btn-speed');
  const seekSlider = document.getElementById('seek-slider');
  const timeCurrent = document.getElementById('time-current');
  const timeTotal = document.getElementById('time-total');
  const activeBadge = document.getElementById('active-passage-badge');
  const activeTitle = document.getElementById('active-passage-title');

  const toggleVowels = document.getElementById('toggle-vowels');
  const toggleBm = document.getElementById('toggle-bm');
  const toggleEn = document.getElementById('toggle-en');
  const toggleAutoscroll = document.getElementById('toggle-autoscroll');
  const toggleLoop = document.getElementById('toggle-loop');
  const toggleTheme = document.getElementById('toggle-theme');
  const loopBar = document.getElementById('loop-bar');
  const loopBarText = document.getElementById('loop-bar-text');
  const btnLoopClear = document.getElementById('btn-loop-clear');

  const SPEEDS = [0.75, 1, 1.25, 1.5, 2];
  let speedIdx = 1;
  let passages = [];
  let activeIdx = 0;
  let loopIdx = -1;
  let showVowels = true;
  let autoScroll = true;
  let isSeeking = false;

  // Strip Arabic diacritics for the optional unvoweled toggle
  const HARAKAT_RE = /[\u064B-\u065F\u0670\u06D6-\u06ED]/g;
  function stripVowels(str) {
    return str.replace(HARAKAT_RE, '');
  }

  function escapeHtml(str) {
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function formatArabicHtml(raw) {
    let text = showVowels ? raw : stripVowels(raw);
    let safe = escapeHtml(text);
    // Highlight «...» Quran/Hadith quotes
    safe = safe.replace(/«([^»]+)»/g, '<span class="ar-quote">«$1»</span>');
    // Style [notes / references]
    safe = safe.replace(/\[([^\]]+)\]/g, '<span class="ar-note">[$1]</span>');
    return safe;
  }

  function formatTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return '00:00';
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }

  // Theme handling (matches main site)
  const THEMES = ['auto', 'light', 'dark'];
  let themeIdx = THEMES.indexOf(localStorage.getItem('dedew-theme') || 'auto');
  if (themeIdx < 0) themeIdx = 0;
  function applyTheme() {
    const t = THEMES[themeIdx];
    document.documentElement.dataset.theme = t === 'auto' ? '' : t;
    if (t === 'auto') document.documentElement.removeAttribute('data-theme');
    toggleTheme.textContent = `Theme: ${t[0].toUpperCase()}${t.slice(1)}`;
    localStorage.setItem('dedew-theme', t);
  }
  applyTheme();
  toggleTheme.addEventListener('click', () => {
    themeIdx = (themeIdx + 1) % THEMES.length;
    applyTheme();
  });

  function renderAudit(audit) {
    if (!audit) return;
    const ul = (audit.bullets || [])
      .map((b) => `<li>${escapeHtml(b)}</li>`)
      .join('');
    auditBody.innerHTML = `<p>${escapeHtml(audit.summary || '')}</p>${ul ? `<ul>${ul}</ul>` : ''}`;
  }

  function renderRefs(refs) {
    if (!refs || !refs.length) return;
    refsSection.hidden = false;
    refsBody.innerHTML = `<ul>${refs.map((r) => `<li>${escapeHtml(r)}</li>`).join('')}</ul>`;
  }

  function renderPassages() {
    container.innerHTML = '';
    chunkNav.innerHTML = '';

    passages.forEach((p, idx) => {
      // Jump pill
      const pill = document.createElement('button');
      pill.type = 'button';
      pill.className = 'chunk-pill';
      pill.dataset.idx = idx;
      pill.textContent = `${p.number} · ${p.start_label}`;
      pill.title = p.title_en;
      pill.addEventListener('click', () => jumpToPassage(idx, true));
      chunkNav.appendChild(pill);

      // Passage card
      const card = document.createElement('article');
      card.className = 'passage-card';
      card.id = `passage-${p.number}`;
      card.dataset.idx = idx;
      card.innerHTML = `
        <header class="passage-header" lang="en">
          <div class="passage-header-left">
            <div class="passage-meta-row">
              <span class="passage-num">Passage ${p.number}</span>
              <button type="button" class="ts-btn" data-jump="${idx}" title="Play from ${p.start_label}">
                ▶ ${escapeHtml(p.start_label)} – ${escapeHtml(p.end_label)}
              </button>
            </div>
            <h2 class="passage-title-en">${escapeHtml(p.title_en)}</h2>
            ${p.title_ar ? `<p class="passage-title-ar" lang="ar" dir="rtl">${escapeHtml(p.title_ar)}</p>` : ''}
          </div>
          <div class="passage-actions">
            <button type="button" class="passage-action-btn" data-loop="${idx}" aria-pressed="false">↻ Loop</button>
          </div>
        </header>

        <div class="lang-block lang-block-ar">
          <span class="lang-label" lang="en">العربية (Audio-Grounded)</span>
          <p class="lang-text-ar" lang="ar" dir="rtl">${formatArabicHtml(p.arabic)}</p>
        </div>

        <div class="lang-block lang-block-bm" lang="ms">
          <span class="lang-label" lang="en">Bahasa Melayu</span>
          <p class="lang-text-bm">${escapeHtml(p.malay)}</p>
        </div>

        <div class="lang-block lang-block-en" lang="en">
          <span class="lang-label">English</span>
          <p class="lang-text-en">${escapeHtml(p.english)}</p>
        </div>
      `;
      container.appendChild(card);
    });

    container.addEventListener('click', (e) => {
      const jumpBtn = e.target.closest('[data-jump]');
      if (jumpBtn) {
        jumpToPassage(Number(jumpBtn.dataset.jump), true);
        return;
      }
      const loopBtn = e.target.closest('[data-loop]');
      if (loopBtn) {
        const idx = Number(loopBtn.dataset.loop);
        setLoop(loopIdx === idx ? -1 : idx);
      }
    });

    setActivePassage(0, false);
  }

  function refreshArabicOnly() {
    const nodes = container.querySelectorAll('.lang-text-ar');
    nodes.forEach((el, idx) => {
      if (passages[idx]) el.innerHTML = formatArabicHtml(passages[idx].arabic);
    });
  }

  function setLoop(idx) {
    loopIdx = idx;
    toggleLoop.setAttribute('aria-pressed', String(loopIdx >= 0));
    container.querySelectorAll('.passage-card').forEach((card, i) => {
      card.classList.toggle('is-looping', i === loopIdx);
      const btn = card.querySelector('[data-loop]');
      if (btn) btn.setAttribute('aria-pressed', String(i === loopIdx));
    });
    if (loopIdx >= 0 && passages[loopIdx]) {
      const p = passages[loopIdx];
      loopBar.hidden = false;
      loopBarText.textContent = `Looping Passage ${p.number} (${p.start_label} – ${p.end_label})`;
      jumpToPassage(loopIdx, true);
    } else {
      loopBar.hidden = true;
    }
  }

  function setActivePassage(idx, shouldScroll = true) {
    if (!passages[idx]) return;
    activeIdx = idx;
    const p = passages[idx];
    activeBadge.textContent = `Passage ${p.number} / ${passages.length}`;
    activeTitle.textContent = p.title_en;

    container.querySelectorAll('.passage-card').forEach((card, i) => {
      card.classList.toggle('is-active', i === idx);
    });
    chunkNav.querySelectorAll('.chunk-pill').forEach((pill, i) => {
      pill.classList.toggle('is-active', i === idx);
      if (i === idx && shouldScroll) {
        pill.scrollIntoView({ behavior: 'smooth', inline: 'center', block: 'nearest' });
      }
    });
    if (shouldScroll && autoScroll) {
      const card = document.getElementById(`passage-${p.number}`);
      if (card) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function jumpToPassage(idx, play = true) {
    if (!passages[idx]) return;
    audioEl.currentTime = passages[idx].start_sec;
    setActivePassage(idx, true);
    if (play) {
      audioEl.play().catch(() => {});
    }
  }

  // Controls
  toggleVowels.addEventListener('click', () => {
    showVowels = !showVowels;
    toggleVowels.setAttribute('aria-pressed', String(showVowels));
    toggleVowels.textContent = showVowels ? 'Vowels: Full (Audio)' : 'Vowels: Unvoweled';
    refreshArabicOnly();
  });

  toggleBm.addEventListener('click', () => {
    const next = toggleBm.getAttribute('aria-pressed') !== 'true';
    toggleBm.setAttribute('aria-pressed', String(next));
    document.body.classList.toggle('hide-bm', !next);
  });

  toggleEn.addEventListener('click', () => {
    const next = toggleEn.getAttribute('aria-pressed') !== 'true';
    toggleEn.setAttribute('aria-pressed', String(next));
    document.body.classList.toggle('hide-en', !next);
  });

  toggleAutoscroll.addEventListener('click', () => {
    autoScroll = !autoScroll;
    toggleAutoscroll.setAttribute('aria-pressed', String(autoScroll));
  });

  toggleLoop.addEventListener('click', () => {
    setLoop(loopIdx >= 0 ? -1 : activeIdx);
  });

  btnLoopClear.addEventListener('click', () => setLoop(-1));

  btnPlay.addEventListener('click', () => {
    if (audioEl.paused) audioEl.play().catch(() => {});
    else audioEl.pause();
  });
  btnPrev.addEventListener('click', () => jumpToPassage(Math.max(0, activeIdx - 1), !audioEl.paused));
  btnNext.addEventListener('click', () => jumpToPassage(Math.min(passages.length - 1, activeIdx + 1), !audioEl.paused));
  btnBack10.addEventListener('click', () => { audioEl.currentTime = Math.max(0, audioEl.currentTime - 10); });
  btnFwd10.addEventListener('click', () => { audioEl.currentTime = Math.min(audioEl.duration || 2436, audioEl.currentTime + 10); });
  btnSpeed.addEventListener('click', () => {
    speedIdx = (speedIdx + 1) % SPEEDS.length;
    audioEl.playbackRate = SPEEDS[speedIdx];
    btnSpeed.textContent = `${SPEEDS[speedIdx]}×`;
  });

  audioEl.addEventListener('play', () => { btnPlay.textContent = '⏸'; btnPlay.setAttribute('aria-label', 'Pause'); });
  audioEl.addEventListener('pause', () => { btnPlay.textContent = '▶'; btnPlay.setAttribute('aria-label', 'Play'); });
  audioEl.addEventListener('loadedmetadata', () => {
    if (Number.isFinite(audioEl.duration)) {
      seekSlider.max = String(audioEl.duration);
      timeTotal.textContent = formatTime(audioEl.duration);
    }
  });

  seekSlider.addEventListener('input', () => {
    isSeeking = true;
    timeCurrent.textContent = formatTime(Number(seekSlider.value));
  });
  seekSlider.addEventListener('change', () => {
    audioEl.currentTime = Number(seekSlider.value);
    isSeeking = false;
  });

  audioEl.addEventListener('timeupdate', () => {
    const t = audioEl.currentTime;
    if (!isSeeking) {
      seekSlider.value = String(t);
      timeCurrent.textContent = formatTime(t);
    }
    if (loopIdx >= 0 && passages[loopIdx]) {
      const lp = passages[loopIdx];
      if (t >= lp.end_sec && lp.end_sec > lp.start_sec) {
        audioEl.currentTime = lp.start_sec;
        return;
      }
    }
    for (let i = passages.length - 1; i >= 0; i--) {
      if (t >= passages[i].start_sec) {
        if (i !== activeIdx) setActivePassage(i, true);
        break;
      }
    }
  });

  document.addEventListener('keydown', (e) => {
    if (e.target.matches('input, textarea, select')) return;
    if (e.code === 'Space') { e.preventDefault(); btnPlay.click(); }
    else if (e.key === 'v' || e.key === 'V') toggleVowels.click();
    else if (e.key === 'r' || e.key === 'R') toggleLoop.click();
    else if (e.key === 'p' || e.key === 'P') btnPrev.click();
    else if (e.key === 'n' || e.key === 'N') btnNext.click();
    else if (e.key === 'j' || e.key === 'J') btnBack10.click();
    else if (e.key === 'l' || e.key === 'L') btnFwd10.click();
  });

  fetch('data/passages.json')
    .then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    })
    .then((data) => {
      passages = data.passages || [];
      renderAudit(data.audit);
      renderPassages();
      renderRefs(data.references);
    })
    .catch((err) => {
      container.innerHTML = `<div class="loading-state">Failed to load transcript: ${escapeHtml(String(err))}</div>`;
    });
})();
