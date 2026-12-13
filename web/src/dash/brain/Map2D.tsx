import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useStore } from '../../store';
import { kindWord } from '../search';
import { dash } from '../store';
import { bf, bs, choose, mapFrame, setPick } from './host';
import { decode, kindGroup, modelOf, stateOf, stateWord, type Model } from './model';

// The 2D map: the same positions as the 3D brain, seen from above (page x and z from the blob, the brain's
// front at the top). Canvas for the points, an SVG overlay for the topic names and the rings. Wheel or pinch
// zooms 0.5 to 8, drag pans; + - 0 and the arrows on the focused map; hit testing by a grid hash. It loads no d3.
type Pt = { id: string; x: number; y: number; r: number; slot: number; a: number; lobe: number };
type View = { k: number; x: number; y: number };
const MAXN = 60, DPR = 2;

function build(m: Model): { pts: Pt[]; box: [number, number, number, number]; centres: { id: string; title: string; x: number; y: number; n: number }[] } {
  const b = m.blob;
  if (!b) return { pts: [], box: [0, 0, 1, 1], centres: [] };
  const xyz = decode(b.nodes.xyz, 'f32') as Float32Array, lobe = decode(b.nodes.lobe, 'u16') as Uint16Array, wt = decode(b.nodes.weight, 'f32') as Float32Array;
  const latest = m.home.pages.reduce((a, p) => { const d = String(p.updated || ''); return d > a ? d : a; }, '');
  const t1 = Date.parse(latest || m.day) || Date.now();
  const pts: Pt[] = [];
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  b.nodes.ids.forEach((id, i) => {
    const p = m.pages.get(id);
    if (!p) return; // a website of the stem
    const l = b.lobes[lobe[i]], x = xyz[i * 3], y = -xyz[i * 3 + 2]; // the front (+z) at the top
    const age = Math.max(0, (t1 - (Date.parse(String(p.updated || p.date || '')) || t1)) / 864e5);
    pts.push({ id, x, y, r: 2 + 5 * Math.sqrt(Math.min(1, Math.max(0, wt[i]))), slot: l && !l.archive && l.slot ? l.slot : 0, a: 0.6 + 0.4 * Math.exp(-age / 120), lobe: lobe[i] });
    x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
  });
  const sum = new Map<number, [number, number, number]>();
  for (const p of pts) { const s = sum.get(p.lobe) || [0, 0, 0]; s[0] += p.x; s[1] += p.y; s[2]++; sum.set(p.lobe, s); }
  const centres = [...sum].filter(([k]) => b.lobes[k] && !b.lobes[k].archive).map(([k, s]) => ({ id: b.lobes[k].id, title: b.lobes[k].title, x: s[0] / s[2], y: s[1] / s[2], n: s[2] }))
    .sort((a, c) => c.n - a.n);
  return { pts, box: pts.length ? [x0, y0, x1, y1] : [0, 0, 1, 1], centres };
}

export default function Map2D() {
  const { home } = useStore(dash);
  const { pick } = useStore(bs);
  const f = useStore(bf);
  const frame = useStore(mapFrame);
  const wrap = useRef<HTMLDivElement>(null), cv = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState<[number, number]>([0, 0]);
  const [view, setView] = useState<View>({ k: 1, x: 0, y: 0 });
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const [theme, setTheme] = useState(0);
  const m = home ? modelOf(home) : null;
  const g = useMemo(() => (m ? build(m) : null), [m]);
  const lobes = m?.blob?.lobes ?? [];
  const [W, H] = size;
  // fit the points into the box, with a margin; the view's k and offset are on top of this
  const fit = useMemo(() => {
    if (!g || !W || !H) return { s: 1, ox: 0, oy: 0 };
    const [x0, y0, x1, y1] = g.box, pad = 28, s = Math.min((W - 2 * pad) / Math.max(1e-6, x1 - x0), (H - 2 * pad) / Math.max(1e-6, y1 - y0));
    return { s, ox: W / 2 - ((x0 + x1) / 2) * s, oy: H / 2 - ((y0 + y1) / 2) * s };
  }, [g, W, H]);
  const sx = useCallback((x: number) => (fit.ox + x * fit.s) * view.k + view.x, [fit, view]);
  const sy = useCallback((y: number) => (fit.oy + y * fit.s) * view.k + view.y, [fit, view]);
  const visible = useCallback((id: string) => {
    const p = m?.pages.get(id);
    return !!p && f.kinds.has(kindGroup(p)) && (p.kind !== 'concept' || f.states.has(stateOf(m!, id) ?? ''));
  }, [m, f.kinds, f.states]);

  // size, theme
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setSize([el.clientWidth, el.clientHeight]));
    ro.observe(el);
    const bump = () => setTheme((t) => t + 1);
    const mq = matchMedia('(prefers-color-scheme: dark)'), mo = new MutationObserver(bump);
    mq.addEventListener('change', bump);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => { ro.disconnect(); mq.removeEventListener('change', bump); mo.disconnect(); };
  }, []);

  // hit testing: a grid hash over the points in world space
  const grid = useMemo(() => {
    if (!g) return null;
    const [x0, y0, x1, y1] = g.box, cell = Math.max(1e-6, Math.max(x1 - x0, y1 - y0) / 48), map = new Map<number, number[]>();
    const key = (cx: number, cy: number) => cx * 4096 + cy;
    g.pts.forEach((p, i) => { const k = key(Math.floor((p.x - x0) / cell), Math.floor((p.y - y0) / cell)); const a = map.get(k); if (a) a.push(i); else map.set(k, [i]); });
    return { cell, x0, y0, map, key };
  }, [g]);
  const hit = useCallback((px: number, py: number): number => {
    if (!g || !grid) return -1;
    const wx = ((px - view.x) / view.k - fit.ox) / fit.s, wy = ((py - view.y) / view.k - fit.oy) / fit.s;
    const reach = 10 / (fit.s * view.k), n = Math.ceil(reach / grid.cell);
    const cx = Math.floor((wx - grid.x0) / grid.cell), cy = Math.floor((wy - grid.y0) / grid.cell);
    let best = -1, bd = reach * reach;
    for (let a = -n; a <= n; a++) for (let b = -n; b <= n; b++) {
      for (const i of grid.map.get(grid.key(cx + a, cy + b)) ?? []) {
        const p = g.pts[i];
        if (!visible(p.id)) continue;
        const d = (p.x - wx) ** 2 + (p.y - wy) ** 2;
        if (d < bd) { bd = d; best = i; }
      }
    }
    return best;
  }, [g, grid, view, fit, visible]);

  const linked = useMemo(() => new Set(pick && !pick.site ? [pick.id, ...pick.info.linked] : []), [pick]);
  const hits = f.hits;

  // draw
  useEffect(() => {
    const c = cv.current;
    if (!c || !g || !W || !H) return;
    const dpr = Math.min(DPR, window.devicePixelRatio || 1);
    c.width = Math.round(W * dpr); c.height = Math.round(H * dpr);
    const ctx = c.getContext('2d')!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const cs = getComputedStyle(document.documentElement), col: string[] = [cs.getPropertyValue('--color-ink-soft').trim() || '#5e584e'];
    for (let k = 1; k <= 8; k++) col.push(cs.getPropertyValue(`--color-data-${k}`).trim() || '#5e584e');
    const dim = linked.size > 0 || !!hits;
    const z = Math.sqrt(view.k);
    for (const p of g.pts) {
      if (!visible(p.id)) continue;
      const x = sx(p.x), y = sy(p.y);
      if (x < -10 || y < -10 || x > W + 10 || y > H + 10) continue;
      const on = linked.size ? linked.has(p.id) : hits ? hits.has(p.id) : true;
      ctx.globalAlpha = dim && !on ? 0.18 : p.a;
      ctx.fillStyle = col[p.slot];
      ctx.beginPath();
      ctx.arc(x, y, p.r * z, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }, [g, W, H, view, sx, sy, visible, linked, hits, theme]);

  // zoom and pan
  const zoomAt = useCallback((px: number, py: number, to: number) => setView((v) => {
    const k = Math.min(8, Math.max(0.5, to)), r = k / v.k;
    return { k, x: px - (px - v.x) * r, y: py - (py - v.y) * r };
  }), []);
  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const on = (e: WheelEvent) => {
      e.preventDefault();
      const b = el.getBoundingClientRect();
      zoomAt(e.clientX - b.left, e.clientY - b.top, view.k * Math.exp(-e.deltaY * 0.0015));
    };
    el.addEventListener('wheel', on, { passive: false });
    return () => el.removeEventListener('wheel', on);
  }, [zoomAt, view.k]);
  const drag = useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(null);
  const pts = useRef(new Map<number, [number, number]>()), pinch = useRef(0);
  const rel = (e: React.PointerEvent) => { const b = wrap.current!.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top] as const; };

  // frame a topic (the outline's click), or the whole map
  useEffect(() => {
    if (!frame.n || !g || !W || !H) return;
    const mine = frame.lobe ? g.pts.filter((p) => lobes[p.lobe]?.id === frame.lobe) : g.pts;
    if (!mine.length) return;
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const p of mine) { x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x); y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y); }
    if (!frame.lobe) { setView({ k: 1, x: 0, y: 0 }); return; }
    const k = Math.min(8, Math.max(0.5, 0.8 * Math.min(W / Math.max(1e-6, (x1 - x0) * fit.s), H / Math.max(1e-6, (y1 - y0) * fit.s))));
    setView({ k, x: W / 2 - (fit.ox + ((x0 + x1) / 2) * fit.s) * k, y: H / 2 - (fit.oy + ((y0 + y1) / 2) * fit.s) * k });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [frame.n]);

  const key = (e: React.KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const s = 40;
    if (e.key === '+' || e.key === '=') zoomAt(W / 2, H / 2, view.k * 1.25);
    else if (e.key === '-' || e.key === '−') zoomAt(W / 2, H / 2, view.k / 1.25);
    else if (e.key === '0') setView({ k: 1, x: 0, y: 0 });
    else if (e.key === 'ArrowLeft') setView((v) => ({ ...v, x: v.x + s }));
    else if (e.key === 'ArrowRight') setView((v) => ({ ...v, x: v.x - s }));
    else if (e.key === 'ArrowUp') setView((v) => ({ ...v, y: v.y + s }));
    else if (e.key === 'ArrowDown') setView((v) => ({ ...v, y: v.y - s }));
    else if (e.key === 'Escape') { bs.get().pick && bs.set({ pick: null }); return; }
    else return;
    e.preventDefault();
  };

  // topic names: biggest first, a name only where it clears the ones already placed; at most 60
  const names = useMemo(() => {
    if (!g || !W) return [];
    const out: { id: string; t: string; x: number; y: number }[] = [], boxes: [number, number, number, number][] = [];
    for (const c of g.centres) {
      if (out.length >= MAXN) break;
      const x = sx(c.x), y = sy(c.y), w = c.title.length * 7 + 6;
      if (x < 0 || y < 12 || x > W || y > H) continue;
      const b: [number, number, number, number] = [x - w / 2, y - 9, x + w / 2, y + 9];
      if (boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) continue;
      boxes.push(b);
      out.push({ id: c.id, t: c.title, x, y });
    }
    return out;
  }, [g, W, H, sx, sy]);

  if (!m || !g || !g.pts.length) return <p className="hempty" id="map-empty">No topics or pages on the map yet. Run /keepfold learn in Claude to start one.</p>;
  const label = `Map of ${g.pts.length.toLocaleString('en')} pages in ${g.centres.length.toLocaleString('en')} topics, seen from above.`;
  const hp = hover != null ? g.pts[hover.i] : null, hpage = hp ? m.pages.get(hp.id) : null;
  const pp = pick && !pick.site ? g.pts.find((p) => p.id === pick.id) : null;
  return (
    <div className="brain-map-box">
      <div className="brain-map" ref={wrap} role="img" aria-label={label} tabIndex={0} onKeyDown={key}
        onPointerDown={(e) => {
          wrap.current!.setPointerCapture(e.pointerId);
          const [x, y] = rel(e);
          pts.current.set(e.pointerId, [x, y]);
          if (pts.current.size === 2) { const [a, b] = [...pts.current.values()]; pinch.current = Math.hypot(a[0] - b[0], a[1] - b[1]); drag.current = null; return; }
          drag.current = { x, y, vx: view.x, vy: view.y, moved: false };
        }}
        onPointerMove={(e) => {
          const [x, y] = rel(e);
          if (pts.current.has(e.pointerId)) pts.current.set(e.pointerId, [x, y]);
          if (pts.current.size === 2) {
            const [a, b] = [...pts.current.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
            if (pinch.current) zoomAt((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, view.k * d / pinch.current);
            pinch.current = d;
            return;
          }
          const d = drag.current;
          if (d && (d.moved || Math.hypot(x - d.x, y - d.y) > 4)) { d.moved = true; setView((v) => ({ ...v, x: d.vx + x - d.x, y: d.vy + y - d.y })); return; }
          const i = hit(x, y);
          if (i < 0) { if (hover) setHover(null); } else if (!hover || hover.i !== i) setHover({ i, x, y });
        }}
        onPointerUp={(e) => {
          const [x, y] = rel(e), d = drag.current;
          pts.current.delete(e.pointerId);
          pinch.current = 0;
          drag.current = null;
          if (d && !d.moved) {
            const i = hit(x, y);
            if (i >= 0) { choose(g.pts[i].id); wrap.current?.focus(); } else if (bs.get().pick) bs.set({ pick: null });
          }
        }}
        onPointerCancel={(e) => { pts.current.delete(e.pointerId); pinch.current = 0; drag.current = null; }}
        onPointerLeave={() => setHover(null)}>
        <canvas ref={cv} style={{ width: W, height: H }} aria-hidden="true" />
        <svg className="brain-map-names" width={W} height={H} aria-hidden="true" focusable="false">
          {names.map((n) => <text key={n.id} x={n.x} y={n.y} textAnchor="middle" dominantBaseline="central">{n.t}</text>)}
          {pp && <circle className="map-ring" cx={sx(pp.x)} cy={sy(pp.y)} r={pp.r * Math.sqrt(view.k) + 5} />}
          {hp && <circle className="map-ring map-ring-hover" cx={sx(hp.x)} cy={sy(hp.y)} r={hp.r * Math.sqrt(view.k) + 4} />}
        </svg>
        {hp && hpage && hover && (
          <div className="brain-tip" aria-hidden="true" style={{ left: hover.x + 14 + 280 > W ? Math.max(8, hover.x - 294) : hover.x + 14, top: hover.y + 14 }}>
            <b>{hpage.title}</b>
            <span className="k">
              <span>{kindWord(hpage.kind)}</span>
              {hpage.kind === 'concept' && stateOf(m, hpage.id) && <span>{stateWord(stateOf(m, hpage.id))}</span>}
              {m.clusters.get(hpage.cluster ?? '') && <span>{m.clusters.get(hpage.cluster ?? '')!.title}</span>}
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
export { setPick };
