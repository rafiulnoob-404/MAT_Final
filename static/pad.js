/* Hand Calculation — a small floating scratch pad for hand-written maths.
 *
 * Deliberately simple: there is no zoom and no panning. The paper itself grows
 * and shrinks with + and −, so there is always room for the next line, and the
 * grid grows with it so the writing stays comfortable. Five paper styles can be
 * swapped with one tap.
 *
 * Two offscreen layers keep it fast and safe:
 *   paperLayer — paper colour + grid/pattern, redrawn only when it changes
 *   inkLayer   — the handwriting; the eraser cuts only this layer, so erasing
 *                can never damage the grid behind it
 * A frame is just two bitmap blits, which is cheap even mid-scribble.
 */
(() => {
  const fab = document.getElementById('pad-fab');
  const panel = document.getElementById('pad-panel');
  const canvas = document.getElementById('pad-canvas');
  const stage = canvas && canvas.parentElement;
  if (!fab || !panel || !canvas || !stage) return;

  const ctx = canvas.getContext('2d');
  const backdrop = document.getElementById('pad-backdrop');
  const head = panel.querySelector('.pad-head');
  const bar = panel.querySelector('.pad-bar');
  const STORE_KEY = 'pad.v1';
  const MAX_UNDO = 120;

  /* Paper size steps as a share of the tallest paper that still fits, so the
     + / - buttons keep working on any screen instead of hitting a ceiling on
     the first tap. The default sits close to the old fixed height. */
  const SIZES = [0.5, 0.625, 0.75, 0.875, 0.97];
  const BASE_INDEX = 2;
  const REF = SIZES[BASE_INDEX];   // the size shown as 100 %
  const PAPERS = ['plain', 'grid', 'ruled', 'dots', 'graph'];

  let open = false;
  let color = '#602031';
  let size = 4;
  let erasing = false;
  let paper = 'grid';
  let strokes = [];          // committed strokes in CSS pixels
  let ops = [];              // undo history: {type:'add'} | {type:'clear', strokes}
  let current = null;        // stroke being drawn
  let drawingId = null;      // pointer that owns the ink stroke
  let w = 0, h = 0, dpr = 1;
  let baseH = 0;             // reference paper height (the 100 % level)
  let maxH = 0;              // tallest the paper may get in this viewport
  let ladderIdx = BASE_INDEX;
  let raf = 0, fitTimer = 0, rectCache = null, tipTimer = 0;

  /* offscreen layers, sized in device pixels like the visible canvas */
  const paperLayer = document.createElement('canvas');
  const inkLayer = document.createElement('canvas');
  const pctx = paperLayer.getContext('2d');
  const ictx = inkLayer.getContext('2d');

  /* ---------- prefs ---------- */
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY) || '{}');
    if (typeof saved.color === 'string' && /^#[0-9a-f]{6}$/i.test(saved.color)) color = saved.color;
    if ([2, 4, 7].includes(saved.size)) size = saved.size;
    if (PAPERS.includes(saved.paper)) paper = saved.paper;
    if (Number.isInteger(saved.scale) && saved.scale >= 0 && saved.scale < SIZES.length) ladderIdx = saved.scale;
  } catch (_) { /* storage can be unavailable; defaults are fine */ }

  const savePrefs = () => {
    try { localStorage.setItem(STORE_KEY, JSON.stringify({ color, size, paper, scale: ladderIdx })); } catch (_) {}
  };

  /* ---------- theme ---------- */
  const isDark = () => document.documentElement.dataset.theme === 'dark';
  // Ink keeps its real colour on both themes, so the dark theme only brightens
  // dark inks slightly to stay readable on the dark paper. The stored colour is
  // never changed — this is a paint-time adjustment only.
  const paintColor = (hex) => {
    if (!isDark()) return hex;
    const n = parseInt(hex.slice(1), 16);
    const r = n >> 16 & 255, g = n >> 8 & 255, b = n & 255;
    const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
    if (lum > 0.35) return hex;              // already bright enough
    const mix = (v) => Math.round(v * 0.45 + 255 * 0.55);
    return '#' + [mix(r), mix(g), mix(b)].map(v => v.toString(16).padStart(2, '0')).join('');
  };
  const cssVar = (name, fallback) => {
    const v = getComputedStyle(stage).getPropertyValue(name).trim();
    return v || fallback;
  };

  /* ---------- geometry ---------- */
  const effScale = () => (baseH && h ? h / baseH : 1);   // 100 % at the default size
  // Pen width follows the paper so bigger squares get a pen that matches them,
  // without ever turning into a slab on the smallest setting.
  const penWidth = () => size * Math.max(0.72, Math.min(1.45, Math.pow(effScale(), 0.5)));
  const eraserWidth = () => Math.max(12, size * 4) * Math.max(0.75, Math.min(1.25, Math.pow(effScale(), 0.35)));

  /* ---------- paper ---------- */
  const paintPaper = () => {
    const W = canvas.width, H = canvas.height;
    paperLayer.width = W;
    paperLayer.height = H;
    pctx.setTransform(1, 0, 0, 1, 0, 0);
    pctx.clearRect(0, 0, W, H);
    pctx.fillStyle = cssVar('--pad-paper', '#fffdf8');
    pctx.fillRect(0, 0, W, H);
    if (paper === 'plain') return;

    pctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const minor = cssVar('--pad-grid', 'rgba(64,70,120,.16)');
    const major = cssVar('--pad-line', 'rgba(64,70,120,.32)');
    const accent = cssVar('--pad-accent', 'rgba(91,20,32,.34)');
    const s = Math.max(0.5, effScale());
    const cell = 22 * s;

    pctx.lineWidth = 1;
    const crisp = (v) => Math.round(v) + 0.5;

    if (paper === 'grid') {
      const big = cell * 5;
      if (cell >= 5) {
        pctx.strokeStyle = minor;
        pctx.beginPath();
        for (let x = cell; x < w; x += cell) { pctx.moveTo(crisp(x), 0); pctx.lineTo(crisp(x), h); }
        for (let y = cell; y < h; y += cell) { pctx.moveTo(0, crisp(y)); pctx.lineTo(w, crisp(y)); }
        pctx.stroke();
      }
      pctx.strokeStyle = major;
      pctx.beginPath();
      for (let x = big; x < w; x += big) { pctx.moveTo(crisp(x), 0); pctx.lineTo(crisp(x), h); }
      for (let y = big; y < h; y += big) { pctx.moveTo(0, crisp(y)); pctx.lineTo(w, crisp(y)); }
      pctx.stroke();
      return;
    }

    if (paper === 'ruled') {
      // horizontal guide lines plus a single margin rule down the left side
      const gap = 30 * s;
      pctx.strokeStyle = minor;
      pctx.beginPath();
      for (let y = gap; y < h; y += gap) { pctx.moveTo(0, crisp(y)); pctx.lineTo(w, crisp(y)); }
      pctx.stroke();
      const mx = Math.round(34 * s) + 0.5;
      pctx.strokeStyle = accent;
      pctx.beginPath();
      pctx.moveTo(mx, 0);
      pctx.lineTo(mx, h);
      pctx.stroke();
      return;
    }

    if (paper === 'dots') {
      const gap = 22 * s;
      pctx.fillStyle = major;
      const r = Math.max(0.8, Math.min(1.5, 1.05 * s));
      for (let y = gap; y < h; y += gap) {
        for (let x = gap; x < w; x += gap) {
          pctx.beginPath();
          pctx.arc(x, y, r, 0, Math.PI * 2);
          pctx.fill();
        }
      }
      return;
    }

    // graph: a fine square mesh with a stronger line every fifth row/column
    const fine = Math.max(6, 11 * s);
    const coarse = fine * 5;
    pctx.strokeStyle = minor;
    pctx.beginPath();
    for (let x = fine; x < w; x += fine) { pctx.moveTo(crisp(x), 0); pctx.lineTo(crisp(x), h); }
    for (let y = fine; y < h; y += fine) { pctx.moveTo(0, crisp(y)); pctx.lineTo(w, crisp(y)); }
    pctx.stroke();
    pctx.strokeStyle = accent;
    pctx.beginPath();
    for (let x = coarse; x < w; x += coarse) { pctx.moveTo(crisp(x), 0); pctx.lineTo(crisp(x), h); }
    for (let y = coarse; y < h; y += coarse) { pctx.moveTo(0, crisp(y)); pctx.lineTo(w, crisp(y)); }
    pctx.stroke();
  };

  /* ---------- ink ---------- */
  const style = (s) => {
    ictx.save();
    ictx.globalCompositeOperation = s.e ? 'destination-out' : 'source-over';
    ictx.strokeStyle = paintColor(s.c);
    ictx.fillStyle = ictx.strokeStyle;
    ictx.lineWidth = s.w;
    ictx.lineCap = 'round';
    ictx.lineJoin = 'round';
  };

  const pathTail = (p, from) => {
    ictx.beginPath();
    if (p.length === 1) {
      ictx.arc(p[0].x, p[0].y, 0.5, 0, Math.PI * 2);
      ictx.fill();
      return;
    }
    ictx.moveTo(p[from].x, p[from].y);
    for (let i = from + 1; i < p.length; i++) ictx.lineTo(p[i].x, p[i].y);
    ictx.stroke();
  };

  const paint = (s) => {
    const p = s.p;
    if (!p.length) return;
    style(s);
    if (p.length === 1) {
      ictx.beginPath();
      ictx.arc(p[0].x, p[0].y, Math.max(0.6, s.w / 2), 0, Math.PI * 2);
      ictx.fill();
    } else {
      ictx.beginPath();
      ictx.moveTo(p[0].x, p[0].y);
      for (let i = 1; i < p.length; i++) ictx.lineTo(p[i].x, p[i].y);
      ictx.stroke();
    }
    ictx.restore();
  };

  // Only the newest increment of a stroke is drawn again, so per-frame cost
  // stays flat no matter how long a scribble (or eraser swipe) gets.
  const TAIL = 16;
  const segment = (s, from) => {
    const p = s.p;
    if (!p.length) return;
    style(s);
    if (p.length === 1) {
      // a tap is a dot, not an empty tail
      ictx.beginPath();
      ictx.arc(p[0].x, p[0].y, Math.max(0.6, s.w / 2), 0, Math.PI * 2);
      ictx.fill();
    } else {
      pathTail(p, from >= TAIL ? p.length - TAIL : Math.max(0, from));
    }
    ictx.restore();
  };

  const compose = () => {
    if (!w || !h) return;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(paperLayer, 0, 0);
    ctx.drawImage(inkLayer, 0, 0);
  };

  // The ink layer is reconciled from the stroke list. Pen strokes paint on top
  // of what is already there; eraser strokes cut into *everything* below, which
  // is why the eraser is replayed as its own final pass instead of being
  // interleaved. Without this an undo (or a resize) brought erased ink back.
  const rebuildInk = () => {
    // Re-assigning width/height CLEARS the canvas and resets its whole context
    // state, so the transform and composite operation must be restored after.
    if (inkLayer.width !== canvas.width || inkLayer.height !== canvas.height) {
      inkLayer.width = canvas.width;
      inkLayer.height = canvas.height;
    }
    ictx.setTransform(1, 0, 0, 1, 0, 0);
    ictx.globalCompositeOperation = 'source-over';
    ictx.globalAlpha = 1;
    ictx.clearRect(0, 0, inkLayer.width, inkLayer.height);
    ictx.setTransform(dpr, 0, 0, dpr, 0, 0);
    strokes.filter(s => !s.e).forEach(paint);
    strokes.filter(s => s.e).forEach(paint);
    if (current) paint(current);
  };

  const repaint = () => { paintPaper(); rebuildInk(); compose(); };

  const newStroke = (pt) => ({
    c: color,
    w: erasing ? eraserWidth() : penWidth(),
    e: erasing,
    p: [pt]
  });

  const addStroke = (s) => {
    strokes.push(s);
    ops.push({ type: 'add' });
    if (ops.length > MAX_UNDO) ops.shift();
    syncTools();
  };

  /* ---------- resize / paper size ---------- */
  const fit = () => {
    if (!open) return;
    const nextW = canvas.clientWidth, nextH = canvas.clientHeight;
    if (!nextW || !nextH) return;
    const nextDpr = Math.min(window.devicePixelRatio || 1, 3);
    if (nextW === w && nextH === h && nextDpr === dpr) return;
    w = nextW; h = nextH; dpr = nextDpr;
    canvas.width = Math.max(1, Math.round(w * dpr));
    canvas.height = Math.max(1, Math.round(h * dpr));
    rectCache = null;
    repaint();
  };

  // Measure the title bar and the tool rows at their natural height. offsetHeight
  // would be distorted by the stretched canvas inside the panel.
  const chromeHeight = () => {
    let total = 0;
    for (const el of [head, bar]) {
      if (!el) continue;
      const r = el.getBoundingClientRect().height;
      const cs = getComputedStyle(el);
      total += r + (parseFloat(cs.marginTop) || 0) + (parseFloat(cs.marginBottom) || 0);
    }
    return total;
  };

  // NOTE: this only ever *reads* geometry. The stage element it measures has
  // flex-shrink:0, so writing a too-large height here would stretch the panel
  // (and every later measurement) instead of being clamped.
  const measureMax = () => {
    const cs = getComputedStyle(panel);
    const rect = panel.getBoundingClientRect();
    let limit = parseFloat(cs.maxHeight);
    if (!limit || Number.isNaN(limit)) limit = window.innerHeight - 16;
    const padT = parseFloat(cs.paddingTop) || 0;
    const padB = parseFloat(cs.paddingBottom) || 0;
    const gap = parseFloat(cs.gap) || 0;
    // bottom border box → content top: padding, borders and the gaps between the
    // three rows (head, paper, tool rows)
    const chrome = rect.height - canvas.getBoundingClientRect().height;
    maxH = Math.max(160, Math.floor(limit - chrome));
    baseH = Math.round(maxH * REF);
  };

  const paperHeight = () => {
    const top = maxH || 1e4;
    return Math.max(120, Math.min(top, Math.round(top * SIZES[ladderIdx])));
  };

  const syncScale = () => {
    const pct = Math.round(SIZES[ladderIdx] / REF * 100);
    scaleVal.textContent = pct + '%';
    scaleVal.title = `Paper ${pct}% of the default size`;
    scaleIn.disabled = ladderIdx >= SIZES.length - 1;
    scaleOut.disabled = ladderIdx <= 0;
  };

  const applyScale = () => {
    if (!maxH) return;
    canvas.style.height = paperHeight() + 'px';
    rectCache = null;
    w = 0; h = 0;          // force fit() to rebuild both layers at the new size
    fit();
    syncScale();
  };

  const relayout = () => {
    if (!open) return;
    measureMax();
    applyScale();
  };

  const scheduleFit = () => {
    rectCache = null;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(fit);
    clearTimeout(fitTimer);
    fitTimer = setTimeout(fit, 260);
  };

  /* ---------- tools ---------- */
  const undoBtn = document.getElementById('pad-undo');
  const clearBtn = document.getElementById('pad-clear');
  const eraserBtn = document.getElementById('pad-eraser');
  const custom = document.getElementById('pad-custom');
  const customWrap = document.getElementById('pad-custom-wrap');
  const scaleIn = document.getElementById('pad-scale-in');
  const scaleOut = document.getElementById('pad-scale-out');
  const scaleVal = document.getElementById('pad-scale-val');
  const tip = document.getElementById('pad-tip');
  const swatches = [...panel.querySelectorAll('.pad-sw')];
  const sizeBtns = [...panel.querySelectorAll('.pad-sizes button')];
  const bgBtns = [...panel.querySelectorAll('.pad-bg')];

  const syncTools = () => {
    undoBtn.disabled = !ops.length;
    clearBtn.disabled = !strokes.length && !current;
    eraserBtn.setAttribute('aria-pressed', String(erasing));
    canvas.classList.toggle('pad-erasing', erasing);
    syncScale();
  };

  const selectColor = (c, fromSwatch) => {
    color = c;
    erasing = false;
    swatches.forEach(b => b.setAttribute('aria-pressed', String(fromSwatch && b.dataset.color === c)));
    customWrap.dataset.on = String(!fromSwatch);
    custom.value = c;
    syncTools();
    savePrefs();
  };

  const selectSize = (s) => {
    size = s;
    if (erasing) syncTools();
    sizeBtns.forEach(b => b.setAttribute('aria-pressed', String(+b.dataset.size === s)));
    savePrefs();
  };

  const selectPaper = (p) => {
    paper = p;
    bgBtns.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.bg === p)));
    paintPaper();
    compose();
    savePrefs();
  };

  swatches.forEach(btn => {
    btn.addEventListener('click', () => selectColor(btn.dataset.color, true));
  });
  custom.addEventListener('input', () => selectColor(custom.value, false));

  sizeBtns.forEach(btn => {
    btn.addEventListener('click', () => selectSize(+btn.dataset.size));
  });

  bgBtns.forEach(btn => {
    btn.addEventListener('click', () => selectPaper(btn.dataset.bg));
  });

  const stepScale = (dir) => {
    const next = Math.min(SIZES.length - 1, Math.max(0, ladderIdx + dir));
    if (next === ladderIdx) return;
    ladderIdx = next;
    applyScale();
    savePrefs();
  };
  scaleIn.addEventListener('click', () => stepScale(1));
  scaleOut.addEventListener('click', () => stepScale(-1));

  eraserBtn.addEventListener('click', () => {
    erasing = !erasing;
    syncTools();
  });

  undoBtn.addEventListener('click', () => {
    const op = ops.pop();
    if (!op) return;
    if (op.type === 'add') strokes.pop();
    else if (op.type === 'clear') strokes = op.strokes;
    rebuildInk();
    compose();
    syncTools();
  });

  clearBtn.addEventListener('click', () => {
    if (!strokes.length && !current) return;
    ops.push({ type: 'clear', strokes });
    if (ops.length > MAX_UNDO) ops.shift();
    strokes = [];
    current = null;
    rebuildInk();
    compose();
    syncTools();
  });

  /* ---------- hint toast ---------- */
  const showTip = (text, ms = 2600) => {
    if (!tip) return;
    tip.textContent = text;
    tip.classList.add('show');
    clearTimeout(tipTimer);
    tipTimer = setTimeout(() => tip.classList.remove('show'), ms);
  };

  /* ---------- pointer input ---------- */
  const position = (e) => {
    const r = rectCache || (rectCache = canvas.getBoundingClientRect());
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  const isMouse = (e) => e.pointerType === 'mouse';

  const abandonStroke = () => {
    if (current) {
      current = null;
      rebuildInk();
      compose();
      syncTools();
    }
  };

  canvas.addEventListener('pointerdown', (e) => {
    if (isMouse(e) && e.button !== 0) return;
    e.preventDefault();
    if (!w || !h) fit();
    rectCache = null;
    if (drawingId !== null) return;   // one pointer draws; extra fingers are ignored
    try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
    drawingId = e.pointerId;
    current = newStroke(position(e));
    segment(current, 0);
    compose();
    syncTools();
  });

  canvas.addEventListener('pointermove', (e) => {
    if (e.pointerId !== drawingId || !current) return;
    const evts = typeof e.getCoalescedEvents === 'function' ? e.getCoalescedEvents() : [];
    const list = evts && evts.length ? evts : [e];
    let added = 0;
    const minGap = Math.max(0.6, size * 0.28);
    for (const ev of list) {
      const p = position(ev);
      const last = current.p[current.p.length - 1];
      if (Math.hypot(p.x - last.x, p.y - last.y) < minGap) continue;
      current.p.push({ x: p.x, y: p.y });
      added++;
    }
    if (!added) return;
    segment(current, current.p.length - added - 1);
    compose();
  });

  const finish = (e) => {
    if (e.pointerId !== drawingId) return;
    try { canvas.releasePointerCapture(e.pointerId); } catch (_) {}
    drawingId = null;
    if (current) {
      addStroke(current);
      current = null;
    }
    compose();
    syncTools();
  };

  canvas.addEventListener('pointerup', finish);
  canvas.addEventListener('pointercancel', finish);
  canvas.addEventListener('pointerleave', (e) => { if (isMouse(e)) rectCache = null; });
  // A stylus or finger resting on the paper must not scroll or zoom the page.
  canvas.addEventListener('touchstart', (e) => e.preventDefault(), { passive: false });
  canvas.addEventListener('touchmove', (e) => e.preventDefault(), { passive: false });
  canvas.addEventListener('contextmenu', (e) => e.preventDefault());

  /* ---------- open / close ---------- */
  let lastFocus = null;

  const setOpen = (next) => {
    if (next === open) return;
    open = next;
    fab.setAttribute('aria-expanded', String(open));
    panel.hidden = !open;
    if (open) {
      lastFocus = document.activeElement;
      // Dim the page behind the pad only where the pad is used like a sheet of
      // paper (touch-first screens); on desktop it stays a floating panel.
      if (backdrop && window.matchMedia('(pointer: coarse)').matches) backdrop.classList.add('show');
      relayout();
      requestAnimationFrame(() => {
        relayout();
        panel.focus({ preventScroll: true });
      });
      showTip('Tap + or − to resize the paper', 3000);
    } else {
      abandonStroke();
      drawingId = null;
      rectCache = null;
      if (backdrop) backdrop.classList.remove('show');
      syncTools();
      if (lastFocus && typeof lastFocus.focus === 'function') lastFocus.focus({ preventScroll: true });
      else fab.focus({ preventScroll: true });
    }
  };

  fab.addEventListener('click', () => setOpen(!open));
  document.getElementById('pad-close').addEventListener('click', () => setOpen(false));
  if (backdrop) backdrop.addEventListener('pointerdown', () => setOpen(false));

  document.addEventListener('keydown', (e) => {
    if (!open) return;
    if (e.key === 'Escape' || e.key === 'Esc') {
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
    }
  });

  window.addEventListener('resize', () => { scheduleFit(); relayout(); });
  window.addEventListener('orientationchange', () => { scheduleFit(); relayout(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) relayout(); });
  if (window.ResizeObserver) new ResizeObserver(scheduleFit).observe(stage);
  // repaint paper and ink when the theme (or its CSS variables) changes
  new MutationObserver(() => { if (open) repaint(); })
    .observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'style'] });

  /* ---------- initial state ---------- */
  selectColor(color, swatches.some(b => b.dataset.color === color));
  selectSize(size);
  bgBtns.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.bg === paper)));
  syncTools();
})();
