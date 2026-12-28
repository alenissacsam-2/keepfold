import { useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react';
import StageRail from './StageRail';
import { langOf, t, tn } from '../../i18n';
import { REDUCE, useMedia } from '../../hooks';
import { useStore } from '../../store';
import { announceLater } from '../../feedback';
import { labelBudget, safeArea, type Label, type Level, type Safe } from './camera';
import type { BrainData } from './data';
import { createEngine, type Engine, type View } from './engine';
import { SLOTS, type Layout } from './layout';
import { useHits } from './hits';
import { bk, pick, unpick, viewOf } from './store';
import HoverCard from './HoverCard';

// The map: a canvas of particle clusters (engine.ts draws it) with the cluster names as real buttons over it, so the keyboard
// and a screen reader reach every cluster. The List is the full keyboard-and-text way to every memory.
const DRAWER_GAP = 16;
const LABEL_PAD = 4; // a name keeps this much clear on every side: two names never touch
let seen: View | null = null; // where the camera looked when the engine was last taken down (a refresh of the data, a trip to the List): the next one starts there

/** What the chrome leaves free, read from the page: the top bar, the card at the right (a sheet on a phone) and the ask bar or tab bar. */
function measure(map: HTMLElement): Safe {
  const r = map.getBoundingClientRect(), box = (q: string) => { const e = document.querySelector<HTMLElement>(q); const b = e?.getBoundingClientRect(); return b && b.width > 0 ? b : null; };
  const bar = box('.bk-top'), card = box('#bk-drawer:not([data-leaving])'), dock = box('.ks-dock') ?? box('.ks-tabs'), phone = matchMedia('(max-width: 767.98px)').matches;
  return safeArea({
    bar: bar ? Math.max(0, bar.bottom - r.top) : 0, dock: dock ? Math.max(0, r.bottom - dock.top) : 0,
    drawer: card && !phone ? Math.max(0, r.right - card.left) : 0, open: !!card && !phone, sheet: card && phone ? card.height + DRAWER_GAP : 0,
  });
}

type Selection = { p: Parameters<Engine['setSel']>[0]; near: Int32Array | null; cluster: number; names: { i: number; text: string }[] };

/** What the engine is told for the picked cluster or page: its place, the ego links and the (at most 50) names the lens writes. */
function engineSelection(D: BrainData, sel: ReturnType<typeof bk.get>['sel']): Selection {
  const L = D.L;
  let p: Selection['p'] = null, near: Int32Array | null = null, cluster = -1;
  const names: Selection['names'] = [];
  if (sel?.kind === 'cluster') {
    const c = D.clusterAt.get(sel.id);
    if (c !== undefined) {
      p = { kind: 'cluster', i: c }; cluster = c;
      const mine: number[] = [];
      for (let i = 0; i < L.n; i++) if (L.cl[i] === c) mine.push(i);
      for (const i of mine.sort((a, b) => L.r[b] - L.r[a]).slice(0, 50)) names.push({ i, text: String(D.pages[i]?.title) });
    }
  } else if (sel?.kind === 'page') {
    const i = D.at.get(sel.id);
    if (i !== undefined) {
      p = { kind: 'page', i }; cluster = L.cl[i];
      const n = ((D.pages[i]?.links ?? []) as string[]).map((l) => D.at.get(l)).filter((x): x is number => x !== undefined && x !== i);
      near = Int32Array.from(n);
      for (const q of [i, ...n].slice(0, 50)) names.push({ i: q, text: String(D.pages[q]?.title) });
    }
  }
  return { p, near, cluster, names };
}

/** Keys on the map: plus, minus and zero zoom, arrows pan, Escape unpicks. */
function mapKey(e: Engine | null, ev: React.KeyboardEvent) {
  if (ev.ctrlKey || ev.metaKey || ev.altKey || !e) return;
  const step = 40;
  if (ev.key === '+' || ev.key === '=') e.zoomBy(1.25);
  else if (ev.key === '-' || ev.key === '−') e.zoomBy(1 / 1.25);
  else if (ev.key === '0') e.reset();
  else if (ev.key === 'ArrowLeft') e.pan(step, 0);
  else if (ev.key === 'ArrowRight') e.pan(-step, 0);
  else if (ev.key === 'ArrowUp') e.pan(0, step);
  else if (ev.key === 'ArrowDown') e.pan(0, -step);
  else if (ev.key === 'Escape') { if (bk.get().sel) { unpick(); ev.stopPropagation(); } return; }
  else return;
  ev.preventDefault();
}

type MapRefs = {
  box: RefObject<HTMLDivElement | null>; cv: RefObject<HTMLCanvasElement | null>; eng: RefObject<Engine | null>; pills: RefObject<(HTMLButtonElement | null)[]>;
};

/** The engine: made for a layout, told the size, and paused while the page is hidden or the window is not in front. */
function useMapEngine(r: MapRefs, D: BrainData, L: Layout, setLv: (f: (v: Level) => Level) => void) {
  const { box, cv, eng, pills } = r;
  useEffect(() => {
    const el = box.current!, c = cv.current!, cs = getComputedStyle(el), read = (v: string) => cs.getPropertyValue(v).trim() || '#888';
    const widths: number[] = [];
    const onPlace = (cx: Float32Array, cy: Float32Array, level: Level, settled: boolean) => {
      el.toggleAttribute('data-moving', !settled); // the names hint the compositor only while they move
      const k = eng.current?.cam.k ?? 1, labels: Label[] = []; // the list is only filled (and so only costs) when the camera has settled
      for (let i = 0; i < L.clusters.length; i++) {
        const p = pills.current[i];
        if (!p) continue;
        p.style.transform = `translate3d(${cx[i].toFixed(1)}px, ${(cy[i] - L.clusters[i].rad * k).toFixed(1)}px, 0)`;
        if (settled) {
          if (!widths[i]) widths[i] = p.offsetWidth || 120;
          const on = bk.get().sel;
          labels.push({ id: String(i), x: cx[i] - widths[i] / 2 - LABEL_PAD, y: cy[i] - L.clusters[i].rad * k - 34 - LABEL_PAD, w: widths[i] + 2 * LABEL_PAD, h: 34 + 2 * LABEL_PAD, pri: (on?.kind === 'cluster' && on.id === L.clusters[i].id ? 1e9 : 0) + L.clusters[i].n });
        }
      }
      if (settled) {
        const keep = new Set(labelBudget(labels, level === 'halo' ? 12 : 50).map((x) => +x.id));
        pills.current.forEach((p, i) => { if (p) p.toggleAttribute('data-hidden', !keep.has(i) && !(bk.get().sel?.kind === 'cluster' && bk.get().sel!.id === L.clusters[i].id)); });
        setLv((v) => (v === level ? v : level));
      }
    };
    const e = createEngine(c, L, { slot: Array.from({ length: SLOTS }, (_, k) => read(`--bk-c${k}`)), coral: read('--bk-coral'), ring: read('--bk-ring'), text: read('--bk-text'), ink: read('--bk-ink') }, { onPlace }, () => matchMedia(REDUCE).matches);
    eng.current = e;
    (c as HTMLCanvasElement & { kfMap?: Engine }).kfMap = e;
    const size = () => { const w = el.clientWidth, h = el.clientHeight; if (w > 0 && h > 0) e.resize(w, h, measure(el), seen); };
    const ro = new ResizeObserver(size);
    ro.observe(el);
    size();
    let focused = true, tm = 0;
    const wake = () => e.wake(!document.hidden && focused);
    const blur = () => { focused = false; wake(); }, focus = () => { focused = true; wake(); };
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('blur', blur);
    window.addEventListener('focus', focus);
    // a memory's coral hour ends: one redraw then
    const arm = () => {
      clearTimeout(tm);
      const ms = e.nextFade(Date.now());
      if (isFinite(ms)) tm = window.setTimeout(() => { e.invalidate(); arm(); }, Math.min(ms + 50, 2 ** 31 - 1));
    };
    arm();
    return () => {
      clearTimeout(tm); ro.disconnect(); seen = e.view() ?? seen; e.destroy(); eng.current = null;
      document.removeEventListener('visibilitychange', wake); window.removeEventListener('blur', blur); window.removeEventListener('focus', focus);
    };
  }, [D, L]);
}

/** The map's pointer: drag pans, two fingers pinch, a tap picks a page or a cluster, hovering names a page. */
function usePointer(eng: RefObject<Engine | null>, view: RefObject<HTMLDivElement | null>, mask: RefObject<Uint8Array | null>, L: Layout, setHover: (h: { i: number; x: number; y: number } | null | ((h: { i: number; x: number; y: number } | null) => { i: number; x: number; y: number } | null)) => void) {
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null), touch = useRef(new Map<number, [number, number]>()), pinch = useRef(0);
  const rel = (ev: { clientX: number; clientY: number }) => { const b = view.current!.getBoundingClientRect(); return [ev.clientX - b.left, ev.clientY - b.top] as const; };
  const skip = (i: number) => !!mask.current && !mask.current[i];
  return {
    onPointerDown: (ev: React.PointerEvent) => {
      view.current!.setPointerCapture(ev.pointerId);
      const [x, y] = rel(ev);
      touch.current.set(ev.pointerId, [x, y]);
      if (touch.current.size === 2) { const [a, b] = [...touch.current.values()]; pinch.current = Math.hypot(a[0] - b[0], a[1] - b[1]); drag.current = null; return; }
      drag.current = { x, y, moved: false };
    },
    onPointerMove: (ev: React.PointerEvent) => {
      const [x, y] = rel(ev);
      if (touch.current.has(ev.pointerId)) touch.current.set(ev.pointerId, [x, y]);
      if (touch.current.size === 2) {
        const [a, b] = [...touch.current.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
        if (pinch.current) eng.current?.zoomBy(d / pinch.current, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
        pinch.current = d;
        return;
      }
      const g = drag.current;
      if (g && (g.moved || Math.hypot(x - g.x, y - g.y) > 4)) { eng.current?.pan(x - g.x, y - g.y); g.x = x; g.y = y; g.moved = true; setHover(null); return; }
      const i = eng.current?.hit(x, y, skip) ?? -1;
      eng.current?.setHover(i);
      setHover((h) => (i < 0 ? (h ? null : h) : h && h.i === i ? h : { i, x, y }));
    },
    onPointerUp: (ev: React.PointerEvent) => {
      const [x, y] = rel(ev), g = drag.current;
      touch.current.delete(ev.pointerId); pinch.current = 0; drag.current = null;
      if (!g || g.moved) return;
      const e = eng.current, i = e?.hit(x, y, skip) ?? -1;
      if (i >= 0) { pick({ kind: 'page', id: L.ids[i] }); view.current?.focus(); return; }
      const c = e?.clusterAtPoint(x, y) ?? -1;
      if (c >= 0) pick({ kind: 'cluster', id: L.clusters[c].id }); else unpick();
    },
    onPointerCancel: (ev: React.PointerEvent) => { touch.current.delete(ev.pointerId); pinch.current = 0; drag.current = null; },
    onPointerLeave: () => { eng.current?.setHover(-1); setHover(null); },
  };
}

export default function Map2D({ D }: { D: BrainData }) {
  const s = useStore(bk);
  const L = D.L, phone = useMedia('(max-width: 767.98px)');
  const box = useRef<HTMLDivElement>(null), cv = useRef<HTMLCanvasElement>(null), view = useRef<HTMLDivElement>(null);
  const eng = useRef<Engine | null>(null), pills = useRef<(HTMLButtonElement | null)[]>([]), mask = useRef<Uint8Array | null>(null);
  const [hover, setHover] = useState<{ i: number; x: number; y: number } | null>(null);
  const [lv, setLv] = useState<Level>('field');

  const hits = useHits(D);
  mask.current = hits;
  // a cluster the filter has emptied steps back
  const lit = useMemo(() => {
    if (!hits) return null;
    const a = new Uint8Array(L.clusters.length);
    for (let i = 0; i < L.n; i++) if (hits[i] && L.cl[i] >= 0) a[L.cl[i]] = 1;
    return a;
  }, [hits, L]);

  useMapEngine({ box, cv, eng, pills }, D, L, setLv);

  // the card opens or closes: the free area changes, so the map refits
  useLayoutEffect(() => { if (box.current) eng.current?.setSafe(measure(box.current)); }, [!!s.sel, phone]);

  // what is picked, and what the filter shows
  useEffect(() => {
    const e = eng.current;
    if (!e) return;
    const { p, near, cluster, names } = engineSelection(D, s.sel);
    e.setSel(p, p?.kind === 'cluster' ? D.links[p.i] : [], near, names);
    e.setTiers(hits, cluster);
  }, [D, s.sel, hits, L]);

  // the map flies to a page when asked (a Home row's "Show in brain")
  useEffect(() => {
    const i = D.at.get(s.fly.id);
    if (s.fly.n && i !== undefined && viewOf(s) === 'map') eng.current?.focusMark(i);
  }, [s.fly.n, s.view, s.can3d, D]);

  // one line for a screen reader when a cluster or a memory is picked
  useEffect(() => {
    const sel = s.sel;
    if (!sel) return;
    const title = sel.kind === 'cluster' ? L.clusters[D.clusterAt.get(sel.id) ?? -1]?.title : D.pages[D.at.get(sel.id) ?? -1]?.title;
    if (title) announceLater(t('Selected {title}.', { title: String(title) }));
  }, [s.sel, D, L]);

  // ---- pointer: drag pans, the wheel and a pinch zoom, a tap picks ----
  const pointer = usePointer(eng, view, mask, L, setHover);
  useEffect(() => {
    const el = box.current!;
    const wheel = (ev: WheelEvent) => { ev.preventDefault(); const b = el.getBoundingClientRect(); eng.current?.zoomBy(Math.exp(-ev.deltaY * 0.0015), ev.clientX - b.left, ev.clientY - b.top); };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);
  const key = (ev: React.KeyboardEvent) => mapKey(eng.current, ev);
  const label = t('Map of {memories} in {clusters}, seen from above. Plus and minus zoom, arrows move, zero resets.', { memories: tn(L.n, '{n} memory', '{n} memories'), clusters: tn(L.clusters.length, '{n} cluster', '{n} clusters') });
  const sel = s.sel, hp = hover ? D.pages[hover.i] : null;
  return (
    <div className="bk-map" ref={box} data-level={lv}>
      <div
        className="bk-view" ref={view} role="img" aria-label={label} tabIndex={0} onKeyDown={key}
        {...pointer}
      >
        <canvas ref={cv} aria-hidden="true" />
        {hover && hp && <HoverCard D={D} i={hover.i} x={hover.x} y={hover.y} w={box.current?.clientWidth ?? 0} />}
      </div>
      {L.clusters.map((c, i) => (
        <button
          key={c.id} type="button" className="bk-pill k-glass" ref={(el) => { pills.current[i] = el; }} lang={langOf(c.title)}
          data-focus={sel?.kind === 'cluster' && sel.id === c.id ? '' : undefined} data-dim={lit && !lit[i] ? '' : undefined} style={{ ['--dot' as string]: `var(--bk-c${c.slot})` }}
          aria-pressed={sel?.kind === 'cluster' && sel.id === c.id} onClick={() => pick({ kind: 'cluster', id: c.id })}
        >
          <i className="bk-dot" aria-hidden="true" />{c.title}<em>{c.n.toLocaleString('en')}</em>
        </button>
      ))}
      {!L.n && <p className="bk-none">{t('No memories yet. Run /keepfold learn in Claude to start one.')}</p>}
      <StageRail zoom={{ in: () => eng.current?.zoomBy(1.25), out: () => eng.current?.zoomBy(1 / 1.25), fit: () => eng.current?.reset(), fitWord: t('Fit the map') }} />
    </div>
  );
}
