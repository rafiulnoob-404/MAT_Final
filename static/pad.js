/* Hand Calculation — a small floating scratch pad for hand-written maths.
 *
 * Ink lives in "paper" coordinates so it survives resizing and can be panned
 * and zoomed. A viewport maps paper space to the screen:  screen = paper * s + o
 * The grid is painted on the same canvas each frame, so grid and ink move and
 * scale together. Two fingers pan/zoom; buttons and Ctrl+wheel also zoom.
 */
(() => {
  const fab = document.getElementById('pad-fab');
  const panel = document.getElementById('pad-panel');
  const canvas = document.getElementById('pad-canvas');
  const stage = canvas && canvas.parentElement;
  if (!fab || !panel || !canvas || !stage) return;

  const ctx = canvas.getContext('2d');
  const backdrop = document.getElementById('pad-backdrop');
  const STORE_KEY = 'pad.v1';
  const MAX_UNDO = 120;
  const CELL = 22;          // minor grid spacing at 100 % zoom (paper px)
  const MAJOR = 5;          // every 5th line is stronger
  const MIN_ZOOM = 0.5;
  const MAX_ZOOM = 4;

  let open = false;
  let color = '#7b1f2b';
  let size = 4;
  let erasing = false;
  let strokes = [];          // committed strokes in paper coordinates
  let ops = [];              // undo history: {type:'add'} | {type:'clear', strokes}
  let current = null;        // stroke being drawn
  let drawingId = null;      // pointer that owns the ink stroke
  let w = 0, h = 0, dpr = 1;
  let raf = 0, fitTimer = 0;
  let rectCache = null;

  /* viewport: paper -> screen */
  let view = { s: 1, ox: 0, oy: 0 };
  let spaceDown = false;
  let tipTimer = 0;

  /* existing pointers touching/held over the canvas (drawing, pinch, wheel) */
  const active = new Map();
  let pinch = null;
  let panId = null;
  let panStart = null;

  /* ---------- prefs ---------- */
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY) || '{}');
    if (typeof saved.color === 'string' && /^#[0-9a-f]{6}$/i.test(saved.color)) color = saved.color;
    if ([2, 4, 7].includes(saved.size)) size = saved.size;
  } catch (_) { /* storage can be unavailable; defaults are fine */ }

  const savePrefs = () => {
    try { localStorage.setItem(STORE_KEY, JSON.stringify({ color, size })); } catch (_) {}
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
  const gridColors = () => {
    const css = getComputedStyle(stage);
    const pick = (name) => css.getPropertyValue(name).trim() || 'rgba(0,0,0,.15)';
    return { g1: pick('--pad-line'), g2: pick('--pad-grid') };
  };
  const refreshColors = () => render();

  /* ---------- viewport maths ---------- */
  const paperToScreen = (p, v = view) => ({ x: p.x * v.s + v.ox, y: p.y * v.s + v.oy });
  const screenToPaper = (x, y, v = view) => ({ x: (x - v.ox) / v.s, y: (y - v.oy) / v.s });
  const setView = (next) => {
    view = {
      s: Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, next.s)),
      ox: next.ox,
      oy: next.oy
    };
    syncZoom();
    render();
  };
  const zoomAt = (factor, cx, cy) => {
    const nextS = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, view.s * factor));
    const k = nextS / view.s;
    setView({ s: nextS, ox: cx - (cx - view.ox) * k, oy: cy - (cy - view.oy) * k });
  };
  const zoomCenter = (factor) => zoomAt(factor, w / 2, h / 2);
  const resetView = () => setView({ s: 1, ox: 0, oy: 0 });

  /* ---------- canvas sizing ---------- */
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
    render();
  };

  const scheduleFit = () => {
    rectCache = null;
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(fit);
    // mobile browsers settle their visible height a moment after the panel opens
    clearTimeout(fitTimer);
    fitTimer = setTimeout(fit, 260);
  };

  /* ---------- painting ---------- */
  const applyWorld = () => ctx.setTransform(dpr * view.s, 0, 0, dpr * view.s, dpr * view.ox, dpr * view.oy);

  const drawGrid = () => {
    // Clear and fill in true device pixels: the canvas context keeps its dpr
    // scale between frames, and a CSS-sized fillRect would leave a tiled remnant.
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = getComputedStyle(stage).backgroundColor || '#fffdf8';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const step = CELL * view.s;
    if (step * MAJOR < 3) return; // too dense to be useful
    const colors = gridColors();
    const minor = step >= 5;
    ctx.lineWidth = 1;
    ctx.beginPath();
    // minor lines
    if (minor) {
      ctx.strokeStyle = colors.g2;
      const x0 = view.ox % step, y0 = view.oy % step;
      for (let x = x0; x < w; x += step) {
        if (Math.round((x - view.ox) / step) % MAJOR === 0) continue;
        ctx.moveTo(Math.round(x) + 0.5, 0); ctx.lineTo(Math.round(x) + 0.5, h);
      }
      for (let y = y0; y < h; y += step) {
        if (Math.round((y - view.oy) / step) % MAJOR === 0) continue;
        ctx.moveTo(0, Math.round(y) + 0.5); ctx.lineTo(w, Math.round(y) + 0.5);
      }
      ctx.stroke();
    }
    // major lines
    const majorStep = step * MAJOR;
    ctx.strokeStyle = colors.g1;
    ctx.beginPath();
    const mx0 = view.ox % majorStep, my0 = view.oy % majorStep;
    for (let x = mx0; x < w; x += majorStep) { ctx.moveTo(Math.round(x) + 0.5, 0); ctx.lineTo(Math.round(x) + 0.5, h); }
    for (let y = my0; y < h; y += majorStep) { ctx.moveTo(0, Math.round(y) + 0.5); ctx.lineTo(w, Math.round(y) + 0.5); }
    ctx.stroke();
  };

  const style = (s) => {
    ctx.save();
    ctx.globalCompositeOperation = s.e ? 'destination-out' : 'source-over';
    ctx.strokeStyle = paintColor(s.c);
    ctx.fillStyle = ctx.strokeStyle;
    ctx.lineWidth = s.w;
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
  };

  const pathTail = (p, from) => {
    ctx.beginPath();
    if (p.length === 1) {
      ctx.arc(p[0].x, p[0].y, 0.5, 0, Math.PI * 2);
      ctx.fill();
      return;
    }
    ctx.moveTo(p[from].x, p[from].y);
    for (let i = from + 1; i < p.length; i++) ctx.lineTo(p[i].x, p[i].y);
    ctx.stroke();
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

  // Only the newest increment of a stroke is drawn again, so per-frame cost
  // stays flat no matter how long a scribble (or eraser swipe) gets.
  const TAIL = 16;
  const segment = (s, from) => {
    const p = s.p;
    if (p.length - from < 1) return;
    style(s);
    pathTail(p, from >= TAIL ? p.length - TAIL : from);
    ctx.restore();
  };

  const render = () => {
    if (!w || !h) return;
    drawGrid();
    applyWorld();
    strokes.forEach(paint);
    if (current) paint(current);
  };

  // Pen width grows a little with zoom so lines stay usable on a zoomed sheet,
  // while never turning into a slab when zoomed far in.
  const penWidth = () => size * Math.max(0.7, Math.min(1.6, Math.pow(view.s, 0.35)));
  const eraserWidth = () => Math.max(12, size * 4) * Math.max(0.75, Math.min(1.3, Math.pow(view.s, 0.25)));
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

  /* ---------- tools ---------- */
  const undoBtn = document.getElementById('pad-undo');
  const clearBtn = document.getElementById('pad-clear');
  const eraserBtn = document.getElementById('pad-eraser');
  const custom = document.getElementById('pad-custom');
  const customWrap = document.getElementById('pad-custom-wrap');
  const swatches = [...panel.querySelectorAll('.pad-sw')];
  const sizeBtns = [...panel.querySelectorAll('.pad-sizes button')];
  const zoomIn = document.getElementById('pad-zoom-in');
  const zoomOut = document.getElementById('pad-zoom-out');
  const zoomReset = document.getElementById('pad-zoom-reset');
  const zoomVal = document.getElementById('pad-zoom-val');
  const tip = document.getElementById('pad-tip');

  const syncZoom = () => {
    zoomVal.textContent = Math.round(view.s * 100) + '%';
    zoomIn.disabled = view.s >= MAX_ZOOM - 0.001;
    zoomOut.disabled = view.s <= MIN_ZOOM + 0.001;
    const moved = view.s !== 1 || Math.abs(view.ox) > 0.5 || Math.abs(view.oy) > 0.5;
    zoomReset.disabled = !moved;
  };

  const syncTools = () => {
    undoBtn.disabled = !ops.length;
    clearBtn.disabled = !strokes.length && !current;
    eraserBtn.setAttribute('aria-pressed', String(erasing));
    canvas.classList.toggle('pad-erasing', erasing);
    syncZoom();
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

  /* ---------- view controls ---------- */
  // Where the zoom buttons should grow/shrink from. Zooming around the canvas
  // centre alone pushed writing near an edge off-screen and looked like zoom
  // was "not working", so follow what the user is actually looking at:
  // the middle of the ink, else the last place they wrote, else the page middle.
  let lastPaperPoint = null;
  const zoomAnchor = () => {
    if (lastPaperPoint) return paperToScreen(lastPaperPoint);
    if (strokes.length) {
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const st of strokes) for (const pt of st.p) {
        if (pt.x < minX) minX = pt.x;
        if (pt.x > maxX) maxX = pt.x;
        if (pt.y < minY) minY = pt.y;
        if (pt.y > maxY) maxY = pt.y;
      }
      if (minX !== Infinity) return paperToScreen({ x: (minX + maxX) / 2, y: (minY + maxY) / 2 });
    }
    return { x: w / 2, y: h / 2 };
  };
  const zoomAround = (factor) => {
    const a = zoomAnchor();
    // keep the anchor inside the sheet so a stroke that grew past an edge still
    // has a sensible place to zoom towards
    zoomAt(factor, Math.min(w, Math.max(0, a.x)), Math.min(h, Math.max(0, a.y)));
  };
  zoomIn.addEventListener('click', () => zoomAround(1.25));
  zoomOut.addEventListener('click', () => zoomAround(0.8));
  zoomReset.addEventListener('click', () => {
    lastPaperPoint = null;
    resetView();
  });

  canvas.addEventListener('wheel', (e) => {
    if (!(e.ctrlKey || e.metaKey)) return; // plain wheel keeps scrolling the page
    e.preventDefault();
    const r = rectCache || (rectCache = canvas.getBoundingClientRect());
    zoomAt(e.deltaY < 0 ? 1.12 : 1 / 1.12, e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });

  /* ---------- hint toast ---------- */
  const showTip = (text, ms = 2400) => {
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
  const twoPts = () => [...active.values()];
  const measure = (pts) => {
    const dx = pts[1].x - pts[0].x, dy = pts[1].y - pts[0].y;
    return {
      d: Math.hypot(dx, dy) || 1,
      cx: (pts[0].x + pts[1].x) / 2,
      cy: (pts[0].y + pts[1].y) / 2
    };
  };

  // The drawing pointer holds pointer capture, which would hide later fingers
  // from this canvas. When a gesture becomes a pinch (or a second finger lands
  // mid-stroke) let the capture go so every finger still reports here.
  const releaseCaptures = () => {
    for (const id of active.keys()) {
      try { canvas.releasePointerCapture(id); } catch (_) {}
    }
  };

  const abandonStroke = () => {
    if (current) {
      current = null;
      render();
      syncTools();
    }
  };

  const beginPinch = () => {
    releaseCaptures();
    abandonStroke();
    panId = null;
    drawingId = null;
    if (panStart) { panStart = null; canvas.classList.remove('pad-moving'); }
    const pts = twoPts();
    if (pts.length < 2) return;
    const m = measure(pts);
    pinch = { d: m.d, cx: m.cx, cy: m.cy, s: view.s, ox: view.ox, oy: view.oy };
    canvas.classList.add('pad-moving');
  };

  const doPinch = () => {
    const pts = twoPts();
    if (pts.length < 2 || !pinch) return;
    const m = measure(pts);
    const s = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, pinch.s * (m.d / pinch.d)));
    const paperAtGesture = screenToPaper(pinch.cx, pinch.cy, { s: pinch.s, ox: pinch.ox, oy: pinch.oy });
    setView({ s, ox: m.cx - paperAtGesture.x * s, oy: m.cy - paperAtGesture.y * s });
  };

  const endPinch = () => {
    pinch = null;
    canvas.classList.remove('pad-moving');
  };

  const isMouse = (e) => e.pointerType === 'mouse';

  canvas.addEventListener('pointerdown', (e) => {
    if (isMouse(e) && e.button !== 0 && e.button !== 1) return; // only left/middle
    e.preventDefault();
    if (w === 0 || h === 0) fit();
    rectCache = null;
    const pos = position(e);
    active.set(e.pointerId, pos);
    if (drawingId === null && panId === null) {
      try { canvas.setPointerCapture(e.pointerId); } catch (_) {}
    }

    // pen/touch must always be able to draw, so a second finger always pins
    if (e.pointerType === 'pen' && active.size > 1) return;
    if (active.size >= 2) { beginPinch(); return; }
    if (spaceDown || (isMouse(e) && e.button === 1)) {
      panId = e.pointerId;
      panStart = { x: e.clientX, y: e.clientY, ox: view.ox, oy: view.oy };
      canvas.classList.add('pad-moving');
      return;
    }
    drawingId = e.pointerId;
    const paperPoint = screenToPaper(pos.x, pos.y);
    current = newStroke(paperPoint);
    if (!erasing) lastPaperPoint = paperPoint; // anchor for the zoom buttons
    render();
    syncTools();
  });

  canvas.addEventListener('pointermove', (e) => {
    const pos = position(e);
    if (active.has(e.pointerId)) active.set(e.pointerId, pos);

    if (pinch) { doPinch(); return; }
    if (panId === e.pointerId && panStart) {
      setView({ s: view.s, ox: panStart.ox + (e.clientX - panStart.x), oy: panStart.oy + (e.clientY - panStart.y) });
      return;
    }
    if (e.pointerId !== drawingId || !current) return;
    const evts = typeof e.getCoalescedEvents === 'function' ? e.getCoalescedEvents() : [];
    const list = evts && evts.length ? evts : [e];
    let added = 0;
    const inv = 1 / view.s;
    for (const ev of list) {
      const p = position(ev);
      const last = current.p[current.p.length - 1];
      const x = (p.x - view.ox) * inv, y = (p.y - view.oy) * inv;
      if (Math.hypot(x - last.x, y - last.y) < 1 / view.s) continue;
      current.p.push({ x, y });
      added++;
    }
    if (added) segment(current, current.p.length - added - 1);
  });

  const finish = (e) => {
    const wasDrawing = e.pointerId === drawingId;
    const wasPanning = e.pointerId === panId;
    active.delete(e.pointerId);
    // the canvas can end up with stray pointers (capture released mid-gesture,
    // browser-synthesised cancels); a single released pointer must never wedge
    // the pad, so treat zero-button moves as hover and prune on any end.
    if (!active.size) pinch = null;
    try { canvas.releasePointerCapture(e.pointerId); } catch (_) {}
    if (wasDrawing && current) {
      addStroke(current);
      current = null;
    }
    if (wasDrawing) drawingId = null;
    if (wasPanning) {
      panId = null;
      panStart = null;
      canvas.classList.remove('pad-moving');
    }
    if (pinch) {
      if (active.size < 2) endPinch();
      else beginPinch(); // keep following the remaining two fingers
    }
    if (!active.size) canvas.classList.remove('pad-moving');
    render();
    syncTools();
  };

  canvas.addEventListener('pointerup', finish);
  canvas.addEventListener('pointercancel', finish);
  // Hover (no button/contact) pointers must not be captured, otherwise the
  // canvas stops seeing new fingers start a pinch.
  canvas.addEventListener('pointerenter', (e) => {
    if (e.pointerType === 'mouse' || active.has(e.pointerId)) return;
    active.set(e.pointerId, position(e));
  });
  canvas.addEventListener('pointerleave', (e) => {
    if (active.has(e.pointerId) && drawingId !== e.pointerId && panId !== e.pointerId) active.delete(e.pointerId);
    if (e.pointerType === 'mouse') rectCache = null;
  });
  // A stylus or finger resting on the paper must not scroll or zoom the page.
  canvas.addEventListener('touchstart', (e) => e.preventDefault(), { passive: false });
  canvas.addEventListener('touchmove', (e) => e.preventDefault(), { passive: false });
  canvas.addEventListener('contextmenu', (e) => e.preventDefault());

  /* hold Space + drag, or middle-drag, to move the paper with a mouse */
  window.addEventListener('keydown', (e) => {
    if (!open || e.code !== 'Space' || e.repeat) return;
    const t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
    e.preventDefault();
    spaceDown = true;
    canvas.classList.add('pad-moving');
  });
  window.addEventListener('keyup', (e) => {
    if (e.code !== 'Space') return;
    spaceDown = false;
    if (!panId) canvas.classList.toggle('pad-moving', !!pinch);
  });

  /* ---------- open / close ---------- */
  let lastFocus = null;

  const setOpen = (next) => {
    if (next === open) return;
    open = next;
    fab.setAttribute('aria-expanded', String(open));
    panel.hidden = !open;
    if (open) {
      lastFocus = document.activeElement;
      refreshColors();
      // Dim the page behind the pad only where the pad is used like a sheet of
      // paper (touch-first screens); on desktop it stays a floating panel.
      if (backdrop && window.matchMedia('(pointer: coarse)').matches) backdrop.classList.add('show');
      requestAnimationFrame(() => {
        fit();
        panel.focus({ preventScroll: true });
      });
      if (window.matchMedia('(pointer: coarse)').matches) {
        showTip('Drag two fingers to move and zoom', 3600);
      } else {
        showTip('Ctrl + scroll to zoom · Space + drag to move', 3600);
      }
    } else {
      abandonStroke();
      active.clear();
      pinch = null;
      panId = null;
      panStart = null;
      rectCache = null;
      canvas.classList.remove('pad-moving');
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

  window.addEventListener('resize', scheduleFit);
  window.addEventListener('orientationchange', scheduleFit);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) scheduleFit(); });
  if (window.ResizeObserver) new ResizeObserver(scheduleFit).observe(stage);
  // re-evaluate the inverted grid when the theme or accent changes
  new MutationObserver(() => { if (open) refreshColors(); })
    .observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'style'] });

  /* ---------- initial state ---------- */
  selectColor(color, swatches.some(b => b.dataset.color === color));
  selectSize(size);
  syncTools();
})();
