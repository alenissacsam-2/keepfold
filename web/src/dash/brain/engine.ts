// The map's canvas engine: it draws the memories as particle clusters and owns the camera, the gestures and the loop.
// One frame is drawn only when something changed (a dirty flag and requestAnimationFrame), never while the page is
// hidden or the window has lost focus, and the draw loop makes no allocation: every array it reads was made by layout.ts.
// Everything it shows is drawn from numbers; note text appears only as canvas text (never markup).
import { fitBounds, labelBudget, safeArea, zoomAbout, zoomLevel, ZOOM_MAX, ZOOM_MIN, type Cam, type Label, type Level, type Safe } from './camera';
import { ALPHAS, BUCKETS, clusterAt, HALO, nearest, SLOTS, type Layout } from './layout';
import { keptLastHour } from './rules';

const TAU = Math.PI * 2;
const TIER_ALPHA = [0.12, 0.38, 1]; // a memory the filter hides, one the selection steps back, one in front
const ARC_FADE_MS = 180, TWEEN_MS = 240, MOVE_IDLE_MS = 120, EGO_MAX = 50;

export type Colors = { slot: string[]; coral: string; ring: string; text: string; ink: string };
export type Pick = { kind: 'page' | 'cluster'; i: number } | null;
export type Hooks = {
  /** after a draw that moved the camera: the clusters' screen places (x, y pairs), and the zoom level */
  onPlace(cx: Float32Array, cy: Float32Array, level: Level, settled: boolean): void;
};
export type Engine = ReturnType<typeof createEngine>;
export type View = { z: number; cx: number; cy: number };

const rgb = (col: string): [number, number, number] => {
  const h = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(col.trim()) ?? /^rgba?\((\d+)[, ]+(\d+)[, ]+(\d+)/.exec(col);
  if (h) return h[0][0] === '#' ? [parseInt(h[1], 16), parseInt(h[2], 16), parseInt(h[3], 16)] : [+h[1], +h[2], +h[3]];
  const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!; // any other colour syntax: let the canvas parse it
  c.fillStyle = col;
  c.fillRect(0, 0, 1, 1);
  const d = c.getImageData(0, 0, 1, 1).data;
  return [d[0], d[1], d[2]];
};
// a soft round glow of one colour, made once: drawImage-d for halos and for the big memories
function glow(col: string, size: number): HTMLCanvasElement {
  const cv = document.createElement('canvas');
  cv.width = cv.height = size;
  const c = cv.getContext('2d')!, [r, g, b] = rgb(col), h = size / 2, gr = c.createRadialGradient(h, h, 0, h, h, h);
  gr.addColorStop(0, `rgba(${r},${g},${b},1)`);
  gr.addColorStop(1, `rgba(${r},${g},${b},0)`);
  c.fillStyle = gr;
  c.fillRect(0, 0, size, size);
  return cv;
}

/** The star field behind the clusters: small seeded points, drawn once for a size (the same picture every time). */
export function drawField(cv: HTMLCanvasElement, W: number, H: number, ink: string) {
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  const c = cv.getContext('2d')!, [r, g, b] = rgb(ink);
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  let s = 7;
  const rnd = () => (s = (s * 16807) % 2147483647) / 2147483647;
  for (let i = 0, n = Math.round((W * H) / 1200); i < n; i++) {
    c.fillStyle = `rgba(${r},${g},${b},${(0.12 + rnd() * 0.35).toFixed(2)})`;
    c.beginPath(); c.arc(rnd() * W, rnd() * H, rnd() * 0.9 + 0.2, 0, TAU); c.fill();
  }
}

/** What one frame's passes read: made once per engine, refreshed at the top of each draw (no allocation per frame). */
type Scene = {
  ctx: CanvasRenderingContext2D; L: Layout; col: Colors; tier: Uint8Array; halo: HTMLCanvasElement[]; dot: HTMLCanvasElement[]; coralGlow: HTMLCanvasElement;
  cam: Cam; W: number; H: number; k: number; zr: number; lv: Level; sel: Pick;
};

// the clusters' places (for the pills) and their halos
function drawHalos(s: Scene, cx: Float32Array, cy: Float32Array) {
  const { ctx, L, cam, k, W, H, lv, sel } = s;
  for (let c = 0; c < L.clusters.length; c++) {
    const C = L.clusters[c], x = C.x * k + cam.x, y = C.y * k + cam.y, R = C.rad * HALO * k;
    cx[c] = x; cy[c] = y;
    if (x + R < 0 || y + R < 0 || x - R > W || y - R > H) continue;
    ctx.globalAlpha = (lv === 'halo' ? 0.55 : 0.26) * (sel && sel.kind === 'cluster' && sel.i !== c ? 0.5 : 1);
    ctx.drawImage(s.halo[C.slot], x - R, y - R, 2 * R, 2 * R);
  }
}

// the memories: one path per (tier, colour, brightness), so a frame is a few dozen fills
function drawMemories(s: Scene) {
  const { ctx, L, cam, k, W, H, zr, tier } = s;
  for (let tr = 0; tr < 3; tr++) {
    const am = TIER_ALPHA[tr] * (s.lv === 'halo' ? 0.7 : 1);
    for (let slot = 0; slot < SLOTS; slot++) {
      ctx.fillStyle = s.col.slot[slot];
      for (let b = 0; b < BUCKETS; b++) {
        const from = L.starts[slot * BUCKETS + b], to = L.starts[slot * BUCKETS + b + 1];
        if (from === to) continue;
        ctx.globalAlpha = ALPHAS[b] * am;
        ctx.beginPath();
        let any = false;
        for (let j = from; j < to; j++) {
          const i = L.order[j];
          if (tier[i] !== tr) continue;
          const x = L.x[i] * k + cam.x, y = L.y[i] * k + cam.y;
          if (x < -8 || y < -8 || x > W + 8 || y > H + 8) continue;
          const r = L.r[i] * zr;
          ctx.moveTo(x + r, y);
          ctx.arc(x, y, r, 0, TAU);
          any = true;
        }
        if (any) ctx.fill();
      }
    }
  }
}

// the bigger stars get a soft glow
function drawBigGlows(s: Scene) {
  const { ctx, L, cam, k, W, H, zr, tier } = s;
  for (let j = 0; j < L.bigIdx.length; j++) {
    const i = L.bigIdx[j];
    if (tier[i] === 0) continue;
    const x = L.x[i] * k + cam.x, y = L.y[i] * k + cam.y, R = L.r[i] * zr * 3;
    if (x < -R || y < -R || x > W + R || y > H + R) continue;
    ctx.globalAlpha = 0.16 * TIER_ALPHA[tier[i]];
    ctx.drawImage(s.dot[L.slot[i]], x - R, y - R, 2 * R, 2 * R);
  }
}

// due for review: a hollow ring, 1.5 px
function drawDueRings(s: Scene) {
  const { ctx, L, cam, k, W, H, zr, tier } = s;
  ctx.strokeStyle = s.col.ring; ctx.lineWidth = 1.5;
  for (let tr = 1; tr < 3; tr++) {
    ctx.globalAlpha = 0.85 * TIER_ALPHA[tr];
    ctx.beginPath();
    for (let j = 0; j < L.dueIdx.length; j++) {
      const i = L.dueIdx[j];
      if (tier[i] !== tr) continue;
      const x = L.x[i] * k + cam.x, y = L.y[i] * k + cam.y;
      if (x < -8 || y < -8 || x > W + 8 || y > H + 8) continue;
      const r = L.r[i] * zr + 3;
      ctx.moveTo(x + r, y);
      ctx.arc(x, y, r, 0, TAU);
    }
    ctx.stroke();
  }
}

// kept in the last hour: the one solid coral
function drawFresh(s: Scene, now: number, stats: { fresh: number }) {
  const { ctx, L, cam, k, zr, tier } = s;
  ctx.fillStyle = s.col.coral;
  for (let j = 0; j < L.keptIdx.length; j++) {
    const i = L.keptIdx[j];
    if (tier[i] === 0 || !keptLastHour(L.kept[i], now)) continue;
    stats.fresh++;
    const x = L.x[i] * k + cam.x, y = L.y[i] * k + cam.y;
    ctx.globalAlpha = 0.5 * TIER_ALPHA[tier[i]];
    ctx.drawImage(s.coralGlow, x - 14, y - 14, 28, 28);
    ctx.globalAlpha = TIER_ALPHA[tier[i]];
    ctx.beginPath(); ctx.arc(x, y, Math.max(2.4, L.r[i] * zr), 0, TAU); ctx.fill();
  }
}

export function createEngine(cv: HTMLCanvasElement, L: Layout, col: Colors, hooks: Hooks, reduced: () => boolean) {
  const ctx = cv.getContext('2d')!;
  const halo = col.slot.map((c) => glow(c, 128)), dot = col.slot.map((c) => glow(c, 32));
  const coralGlow = glow(col.coral, 64);
  const tier = new Uint8Array(L.n).fill(2);
  const scene: Scene = { ctx, L, col, tier, halo, dot, coralGlow, cam: { k: 1, x: 0, y: 0 }, W: 0, H: 0, k: 1, zr: 1, lv: 'halo', sel: null };
  const cx = new Float32Array(L.clusters.length), cy = new Float32Array(L.clusters.length);
  const ego = { idx: new Int32Array(EGO_MAX), n: 0, text: [] as string[], width: [] as number[], placed: [] as Label[], from: -1 };
  let W = 0, H = 0, dpr = 1, cam: Cam = { k: 1, x: 0, y: 0 }, fitK = 1, safe: Safe = safeArea({ bar: 0, dock: 0, drawer: 0, open: false });
  let dirty = true, raf = 0, awake = true, moving = 0, movingTimer = 0;
  let sel: Pick = null, hover = -1, links: { c: number; w: number }[] = [], linkFrom = -1, arcAt = 0;
  let egoLinks: Int32Array | null = null;
  let tween: { from: Cam; to: Cam; t0: number } | null = null;
  const stats = { ms: 0, frames: 0, arcs: 0, fresh: 0 }; // numbers a test (and a trace) can read: the last frame's time, frames drawn, arcs and coral memories in it

  const level = (): Level => zoomLevel(cam.k / fitK);
  const schedule = () => { if (!raf && awake) raf = requestAnimationFrame(frame); };
  const invalidate = () => { dirty = true; schedule(); };
  const settle = () => { // the camera has been still for a moment: labels may be placed and the pills told
    moving = 0;
    placeEgo();
    hooks.onPlace(cx, cy, level(), true);
    invalidate();
  };
  const stir = () => { moving = 1; clearTimeout(movingTimer); movingTimer = window.setTimeout(settle, MOVE_IDLE_MS); };
  const setCam = (c: Cam, noStir = false) => { cam = c; if (!noStir) stir(); invalidate(); };

  function frame(t: number) {
    raf = 0;
    if (!awake) return;
    if (tween) {
      const u = Math.min(1, (t - tween.t0) / TWEEN_MS), e = 1 - (1 - u) ** 3;
      cam = { k: tween.from.k + (tween.to.k - tween.from.k) * e, x: tween.from.x + (tween.to.x - tween.from.x) * e, y: tween.from.y + (tween.to.y - tween.from.y) * e };
      dirty = true;
      if (u >= 1) { tween = null; settle(); }
    }
    const fading = arcAt > 0 && !reduced() && t - arcAt < ARC_FADE_MS;
    if (dirty || fading) { dirty = false; draw(t, fading); }
    if (tween || fading) schedule();
  }

  function draw(t: number, fading: boolean) {
    const t0 = performance.now(), now = Date.now(), k = cam.k, z = k / fitK, zr = Math.min(2.4, Math.max(0.75, Math.sqrt(z)));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const lv = level();
    stats.arcs = 0; stats.fresh = 0;
    scene.cam = cam; scene.W = W; scene.H = H; scene.k = k; scene.zr = zr; scene.lv = lv; scene.sel = sel;
    drawHalos(scene, cx, cy);
    drawMemories(scene);
    drawBigGlows(scene);
    drawDueRings(scene);
    drawFresh(scene, now, stats);
    if (sel && sel.kind === 'cluster') drawArcs(t, fading, k);
    if (lv === 'ego') drawEgo(k);
    ctx.strokeStyle = col.ring; ctx.lineWidth = 1.5;
    if (hover >= 0) ring(hover, k, zr, 0.6);
    if (sel && sel.kind === 'page') ring(sel.i, k, zr, 1); // the picked page, and the one under the pointer
    ctx.globalAlpha = 1;
    hooks.onPlace(cx, cy, lv, !moving);
    stats.ms = performance.now() - t0; stats.frames++;
  }

  function ring(i: number, k: number, zr: number, a: number) {
    ctx.globalAlpha = a;
    ctx.beginPath(); ctx.arc(L.x[i] * k + cam.x, L.y[i] * k + cam.y, L.r[i] * zr + 5, 0, TAU); ctx.stroke();
  }

  // bridge arcs to the linked clusters: quadratic, 1 px, alpha .18 to .28, a light glow, fading in over 180 ms
  function drawArcs(t: number, fading: boolean, k: number) {
    const c = sel!.i, a = L.clusters[c];
    if (!a) return;
    const fade = reduced() || !fading ? 1 : Math.min(1, (t - arcAt) / ARC_FADE_MS), ax = a.x * k + cam.x, ay = a.y * k + cam.y;
    stats.arcs = links.length;
    let max = 1;
    for (let j = 0; j < links.length; j++) if (links[j].w > max) max = links[j].w;
    ctx.lineWidth = 1;
    for (let j = 0; j < links.length; j++) {
      const l = links[j], b = L.clusters[l.c];
      if (!b) continue;
      const bx = b.x * k + cam.x, by = b.y * k + cam.y, dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1;
      ctx.globalAlpha = (0.18 + 0.1 * (l.w / max)) * fade;
      ctx.strokeStyle = col.slot[b.slot];
      ctx.shadowColor = col.slot[b.slot]; ctx.shadowBlur = 8;
      ctx.beginPath(); ctx.moveTo(ax, ay);
      ctx.quadraticCurveTo((ax + bx) / 2 - (dy / len) * len * 0.2, (ay + by) / 2 + (dx / len) * len * 0.2, bx, by);
      ctx.stroke();
    }
    ctx.shadowBlur = 0;
  }

  // the ego lens (zoomed in): the picked page's links, and the names of the memories around the focus
  function drawEgo(k: number) {
    if (sel && sel.kind === 'page' && egoLinks && egoLinks.length) {
      ctx.globalAlpha = 0.5; ctx.strokeStyle = col.ring; ctx.lineWidth = 1;
      ctx.beginPath();
      const fx = L.x[sel.i] * k + cam.x, fy = L.y[sel.i] * k + cam.y;
      for (let j = 0; j < egoLinks.length; j++) { const q = egoLinks[j]; ctx.moveTo(fx, fy); ctx.lineTo(L.x[q] * k + cam.x, L.y[q] * k + cam.y); }
      ctx.stroke();
    }
    if (moving || tween) return; // names wait until the camera is still
    ctx.globalAlpha = 0.92; ctx.fillStyle = col.text; ctx.strokeStyle = col.ink; ctx.lineWidth = 3; ctx.lineJoin = 'round'; ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
    for (let j = 0; j < ego.placed.length; j++) { const p = ego.placed[j]; ctx.strokeText(ego.text[+p.id], p.x, p.y + p.h / 2); ctx.fillText(ego.text[+p.id], p.x, p.y + p.h / 2); } // the dark edge keeps a name readable over the points
  }

  // which names the ego lens writes: the memories of the picked topic, or the linked ones of the picked page, at most 50, none overlapping
  function placeEgo() {
    ego.placed = [];
    if (level() !== 'ego' || !ego.n) return;
    ctx.font = `12px ${getComputedStyle(cv).fontFamily}`;
    const cand: Label[] = [];
    for (let j = 0; j < ego.n; j++) {
      const i = ego.idx[j], x = L.x[i] * cam.k + cam.x, y = L.y[i] * cam.k + cam.y;
      if (x < 0 || y < 0 || x > W || y > H) continue;
      if (!ego.width[j]) ego.width[j] = ctx.measureText(ego.text[j]).width;
      cand.push({ id: String(j), x: x + 8, y: y - 8, w: ego.width[j], h: 16, pri: L.r[i] });
    }
    ego.placed = labelBudget(cand, Math.max(0, EGO_MAX - L.clusters.length)); // 50 labels in all: the topics' names count
  }

  // ---- what the page tells the engine ----
  const target = (c: Cam, animate: boolean) => {
    if (animate && !reduced()) { tween = { from: cam, to: c, t0: performance.now() }; schedule(); } else { tween = null; cam = c; stir(); invalidate(); }
  };
  const fit = () => fitBounds(L.box, W, H, safe);
  const sizeCanvas = () => { dpr = Math.min(2, window.devicePixelRatio || 1); cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); };

  const api = {
    stats, level, get cam() { return cam; }, get fitK() { return fitK; },
    /** The canvas is W x H (CSS px) and the chrome leaves `s` free. The first call fits the whole map. */
    resize(w: number, h: number, s: Safe, start?: View | null) {
      const was = W ? api.view() : start ?? null; // where the learner was looking: a resize, or a refreshed layout, keeps it
      W = w; H = h; safe = s;
      sizeCanvas();
      const f = fit();
      fitK = f.k;
      if (was) {
        const k = Math.min(fitK * ZOOM_MAX, Math.max(fitK * ZOOM_MIN, fitK * was.z));
        cam = { k, x: (safe.left + (W - safe.right)) / 2 - was.cx * k, y: (safe.top + (H - safe.bottom)) / 2 - was.cy * k };
      } else cam = f;
      invalidate(); settle();
    },
    /** The chrome's safe area changed (the drawer opened or closed): refit; a map zoomed in keeps its zoom and only moves over. */
    setSafe(s: Safe) {
      const old = safe;
      safe = s;
      if (!W) return;
      const f = fit(), z = cam.k / fitK;
      fitK = f.k;
      if (z >= 0.55 && z <= 1.25) target(f, true);
      else target({ k: cam.k, x: cam.x + (s.left - s.right - (old.left - old.right)) / 2, y: cam.y + (s.top - s.bottom - (old.top - old.bottom)) / 2 }, true);
    },
    reset() { target(fit(), true); },
    /** Where the camera looks: its zoom over the fit's and the world point in the middle of the free area. */
    view(): View | null { return !W ? null : { z: cam.k / fitK, cx: ((safe.left + (W - safe.right)) / 2 - cam.x) / cam.k, cy: ((safe.top + (H - safe.bottom)) / 2 - cam.y) / cam.k }; },
    zoomBy(f: number, px = W / 2, py = H / 2) { tween = null; setCam(zoomAbout(cam, fitK, px, py, cam.k * f)); },
    pan(dx: number, dy: number) { tween = null; setCam({ ...cam, x: cam.x + dx, y: cam.y + dy }); },
    /** Bring memory i into the middle of the free area, zoomed in to the ego lens. */
    focusMark(i: number) {
      const k = Math.max(cam.k, fitK * 1.6), mx = (safe.left + (W - safe.right)) / 2, my = (safe.top + (H - safe.bottom)) / 2;
      target({ k, x: mx - L.x[i] * k, y: my - L.y[i] * k }, true);
    },
    /** Which memories show at full strength (filter), which step back (selection), by tier 0, 1, 2. */
    setTiers(mask: Uint8Array | null, cluster: number) {
      for (let i = 0; i < L.n; i++) tier[i] = mask && !mask[i] ? 0 : cluster >= 0 && L.cl[i] !== cluster ? 1 : 2;
      invalidate();
    },
    setSel(p: Pick, linked: { c: number; w: number }[], near: Int32Array | null, names: { i: number; text: string }[]) {
      const was = sel;
      sel = p; links = linked; egoLinks = near;
      ego.n = Math.min(EGO_MAX, names.length);
      ego.text = names.slice(0, EGO_MAX).map((x) => x.text); ego.width = [];
      for (let j = 0; j < ego.n; j++) ego.idx[j] = names[j].i;
      if (p && p.kind === 'cluster' && !(was && was.kind === 'cluster' && was.i === p.i)) arcAt = performance.now();
      placeEgo();
      invalidate();
    },
    setHover(i: number) { if (i !== hover) { hover = i; invalidate(); } },
    /** Where memory i is on the canvas now (a test hovers it). */
    at(i: number): [number, number] { return [L.x[i] * cam.k + cam.x, L.y[i] * cam.k + cam.y]; },
    invalidate,
    /** Hit tests (no allocation): the memory under a screen point, or the topic whose halo holds it. */
    hit(px: number, py: number, skip?: (i: number) => boolean): number { return nearest(L, (px - cam.x) / cam.k, (py - cam.y) / cam.k, 10 / cam.k, skip); },
    clusterAtPoint(px: number, py: number): number { return clusterAt(L, (px - cam.x) / cam.k, (py - cam.y) / cam.k); },
    /** Pause and resume (the page hid, the window lost focus). */
    wake(on: boolean) { awake = on; if (on) invalidate(); else if (raf) { cancelAnimationFrame(raf); raf = 0; } },
    /** The next expiry of a memory's coral hour, in ms from now: the page asks for a redraw then. */
    nextFade(now: number): number {
      let best = Infinity;
      for (let j = 0; j < L.keptIdx.length; j++) { const left = L.kept[L.keptIdx[j]] + 3_600_000 - now; if (left > 0 && left < best) best = left; }
      return best;
    },
    destroy() { cancelAnimationFrame(raf); clearTimeout(movingTimer); raf = 0; awake = false; },
  };
  return api;
}
