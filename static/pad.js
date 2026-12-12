/* "হাতে হিসাব" — a small floating scratch pad for hand-written maths.
 * Ink is kept as a list of strokes so undo, clear and window resizing all
 * redraw cleanly. The paper grid is a CSS background; the canvas above it is
 * transparent, which lets the eraser cut through ink without touching the grid.
 */
(() => {
  const fab = document.getElementById('pad-fab');
  const panel = document.getElementById('pad-panel');
  const canvas = document.getElementById('pad-canvas');
  const sheet = canvas && canvas.parentElement;
  if (!fab || !panel || !canvas || !sheet) return;

  const ctx = canvas.getContext('2d');
  const STORE_KEY = 'pad.v1';
  const MAX_UNDO = 120;

  let open = false;
  let color = '#7b1f2b';
  let size = 4;
  let erasing = false;
  let strokes = [];          // committed strokes
  let ops = [];              // undo history: {type:'add'} | {type:'clear', strokes}
  let current = null;        // stroke being drawn
  let pointerId = null;
  let w = 0, h = 0, dpr = 1;
  let raf = 0, fitTimer = 0;
  let bounds = null; // cached canvas rect, refreshed when a stroke starts

  /* remember the last colour and pen width on this browser */
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY) || '{}');
    if (typeof saved.color === 'string' && /^#[0-9a-f]{6}$/i.test(saved.color)) color = saved.color;
    if ([2, 4, 7].includes(saved.size)) size = saved.size;
  } catch (_) { /* storage can be unavailable; defaults are fine */ }

  const savePrefs = () => {
    try { localStorage.setItem(STORE_KEY, JSON.stringify({ color, size })); } catch (_) {}
  };

  /* ---------- canvas sizing ---------- */
  const fit = () => {
    if (!open) return;
    // clientWidth/clientHeight ignore the panel's opening transform, so the
    // backing store is sized to the settled layout from the first frame.
    const nextW = canvas.clientWidth, nextH = canvas.clientHeight;
    if (!nextW || !nextH) return;
    const nextDpr = Math.min(window.devicePixelRatio || 1, 3);
    if (nextW === w && nextH === h && nextDpr === dpr) return;
    const sx = w ? nextW / w : 1, sy = h ? nextH / h : 1;
    if (w && (sx !== 1 || sy !== 1)) {
      strokes.forEach(s => s.p.forEach(p => { p.x *= sx; p.y *= sy; }));
      if (current) current.p.forEach(p => { p.x *= sx; p.y *= sy; });
    }
    w = nextW; h = nextH; dpr = nextDpr;
    canvas.width = Math.max(1, Math.round(w * dpr));
    canvas.height = Math.max(1, Math.round(h * dpr));
    // keep line widths visually identical on high-density screens
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    render();
  };

  const scheduleFit = () => {
    bounds = null;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(fit);
    // mobile browsers settle their visible height a moment after the panel opens
    clearTimeout(fitTimer);
    fitTimer = setTimeout(fit, 260);
  };

  /* ---------- drawing ---------- */
  const style = (s) => {
    ctx.save();
    ctx.globalCompositeOperation = s.e ? 'destination-out' : 'source-over';
    ctx.strokeStyle = s.c;
    ctx.fillStyle = s.c;
    ctx.lineWidth = s.w;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
  };

  const paint = (s) => {
    const p = s.p;
    if (!p.length) return;
    style(s);
    if (p.length === 1) {
      ctx.beginPath();
      ctx.arc(p[0].x, p[0].y, s.w / 2, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.moveTo(p[0].x, p[0].y);
      for (let i = 1; i < p.length; i++) ctx.lineTo(p[i].x, p[i].y);
      ctx.stroke();
    }
    ctx.restore();
  };

  // Draw only the newest increment of a stroke. Long strokes (and the eraser,
  // which gets a wide brush) are redrawn as their last few segments only, so
  // per-frame cost stays flat no matter how long a scribble gets.
  const TAIL = 24;
  const segment = (s, from) => {
    const p = s.p;
    if (p.length - from < 1) return;
    const start = from >= TAIL ? p.length - TAIL : from;
    style(s);
    ctx.beginPath();
    if (p.length === 1 || p.length - start === 1) {
      const last = p[p.length - 1];
      ctx.arc(last.x, last.y, s.w / 2, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.moveTo(p[start].x, p[start].y);
      for (let i = start + 1; i < p.length; i++) ctx.lineTo(p[i].x, p[i].y);
      ctx.stroke();
    }
    ctx.restore();
  };

  const render = () => {
    ctx.clearRect(0, 0, w, h);
    strokes.forEach(paint);
    if (current) paint(current);
  };

  const eraserWidth = () => Math.max(14, size * 4);

  const newStroke = (x, y) => ({
    c: color,
    w: erasing ? eraserWidth() : size,
    e: erasing,
    p: [{ x, y }]
  });

  const point = (e) => {
    const r = bounds || (bounds = canvas.getBoundingClientRect());
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  const addStroke = (s) => {
    strokes.push(s);
    ops.push({ type: 'add' });
    if (ops.length > MAX_UNDO) ops.shift();
    syncTools();
  };

  /* ---------- tools ---------- */
  const undoBtn = document.getElementById('pad-undo');
  const clearBtn = document.getElementById('pad-clear');
  const eraserBtn = document.getElementById('pad-eraser');
  const custom = document.getElementById('pad-custom');
  const customWrap = document.getElementById('pad-custom-wrap');
  const swatches = [...panel.querySelectorAll('.pad-sw')];
  const sizeBtns = [...panel.querySelectorAll('.pad-sizes button')];

  const syncTools = () => {
    undoBtn.disabled = !ops.length;
    clearBtn.disabled = !strokes.length && !current;
    eraserBtn.setAttribute('aria-pressed', String(erasing));
    canvas.classList.toggle('pad-erasing', erasing);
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

  swatches.forEach(btn => {
    btn.addEventListener('click', () => selectColor(btn.dataset.color, true));
  });
  custom.addEventListener('input', () => selectColor(custom.value, false));

  sizeBtns.forEach(btn => {
    btn.addEventListener('click', () => selectSize(+btn.dataset.size));
  });

  eraserBtn.addEventListener('click', () => {
    erasing = !erasing;
    syncTools();
  });

  undoBtn.addEventListener('click', () => {
    const op = ops.pop();
    if (!op) return;
    if (op.type === 'add') strokes.pop();
    else if (op.type === 'clear') strokes = op.strokes;
    render();
    syncTools();
  });

  clearBtn.addEventListener('click', () => {
    if (!strokes.length && !current) return;
    ops.push({ type: 'clear', strokes });
    if (ops.length > MAX_UNDO) ops.shift();
    strokes = [];
    current = null;
    render();
    syncTools();
  });

  /* ---------- pointer input (mouse, touch, stylus) ---------- */
  canvas.addEventListener('pointerdown', (e) => {
    if (pointerId !== null) return;
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    e.preventDefault();
    pointerId = e.pointerId;
    if (w === 0 || h === 0) fit();
    bounds = null;
    try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
    const pt = point(e);
    current = newStroke(pt.x, pt.y);
    paint(current);
    syncTools();
  });

  const extend = (e) => {
    if (e.pointerId !== pointerId || !current) return;
    const evts = typeof e.getCoalescedEvents === 'function' ? e.getCoalescedEvents() : [];
    const list = evts && evts.length ? evts : [e];
    let added = 0;
    for (const ev of list) {
      const pt = point(ev);
      const last = current.p[current.p.length - 1];
      // skip near-duplicate samples to keep strokes light
      if (Math.hypot(pt.x - last.x, pt.y - last.y) < 1) continue;
      current.p.push(pt);
      added++;
    }
    if (added) segment(current, current.p.length - added - 1);
  };

  canvas.addEventListener('pointermove', (e) => {
    if (e.pointerId !== pointerId) return;
    e.preventDefault();
    extend(e);
  });

  const finish = (e) => {
    if (e.pointerId !== pointerId) return;
    try { canvas.releasePointerCapture(e.pointerId); } catch (_) {}
    pointerId = null;
    if (current) {
      addStroke(current);
      current = null;
    }
    syncTools();
  };

  canvas.addEventListener('pointerup', finish);
  canvas.addEventListener('pointercancel', finish);
  canvas.addEventListener('lostpointercapture', (e) => {
    if (e.pointerId === pointerId) finish(e);
  });
  // A stylus or finger resting on the pad must not scroll or zoom the page.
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
      requestAnimationFrame(() => {
        fit();
        panel.focus({ preventScroll: true });
      });
    } else {
      if (pointerId !== null) {
        try { canvas.releasePointerCapture(pointerId); } catch (_) {}
      }
      pointerId = null;
      current = null;
      bounds = null;
      syncTools();
      if (lastFocus && typeof lastFocus.focus === 'function') lastFocus.focus({ preventScroll: true });
      else fab.focus({ preventScroll: true });
    }
  };

  fab.addEventListener('click', () => setOpen(!open));
  document.getElementById('pad-close').addEventListener('click', () => setOpen(false));

  document.addEventListener('keydown', (e) => {
    if (!open) return;
    if (e.key === 'Escape' || e.key === 'Esc') {
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
    }
  });

  window.addEventListener('resize', scheduleFit);
  window.addEventListener('orientationchange', scheduleFit);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) scheduleFit(); });
  if (window.ResizeObserver) new ResizeObserver(scheduleFit).observe(sheet);

  /* ---------- initial state ---------- */
  selectColor(color, swatches.some(b => b.dataset.color === color));
  selectSize(size);
  syncTools();
})();
