import { useEffect, useRef, useState, type RefObject } from 'react';
import { announceLater } from '../../feedback';
import { t } from '../../i18n';
import { useStore } from '../../store';
import { dapi } from '../api';
import { asksOf } from '../home/Asked';
import { LIVE } from '../mode';
import type { BrainData } from './data';
import { stageSafe } from './camera';
import { COLORS, engine, h3 } from './host';
import HoverCard, { SiteTip } from './HoverCard';
import { useHits } from './hits';
import { useMesh } from './mesh';
import { enginePages, siteWords } from './model';
import { keptLastHour } from './rules';
import StageRail from './StageRail';
import { brainLook, setBrainLook } from './look';
import { bk, pick, unpick, type View } from './store';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The 3D stage: the brain or the galaxy, drawn by the engine (host.ts) in the div this renders empty. What React keeps is the
// store's side of it: a pick on the stage opens the card, a pick from anywhere else (a Home row, the card's own links) flies the
// engine there, the filter lights its matches, and the hover card is ours (the engine then draws no title of its own).
let seen: { camera: any; galaxy: boolean } | null = null; // where the camera looked when the engine was last taken down: a refresh of the data starts there

const galaxyOf = (v: View) => v === 'galaxy';
/** The pages with a `fresh` flag for the engine: kept in the last hour, the only ones that get a streak in the galaxy. */
const freshOf = (D: BrainData, pages: ReturnType<typeof enginePages>) => { const now = Date.now(); return pages.map((p) => ({ ...p, fresh: keptLastHour(D.L.kept[D.at.get(p.id) ?? -1], now) })); };
const KEY = { in: '+', out: '-', fit: '0' };
/** The things on the stage the labels keep off, and whose size is told to the engine: the title, the tools, the card, the key, the rails, the dock, the pull tab and the ask bar. */
const CHROME = '.bk-title, .bk-tools, #bk-drawer:not([data-leaving]), .bk-legend, .bk-key-body:not([hidden]), .bk-rails, .bk-rail, .bk-pull, .ks-dock';
/** The boxes the stage's labels keep off, in the stage's own pixels. */
function overlays(box: HTMLElement): number[][] {
  const r = box.getBoundingClientRect(), out: number[][] = [];
  for (const e of document.querySelectorAll<HTMLElement>(CHROME)) {
    const b = e.getBoundingClientRect();
    if (b.width > 0) out.push([b.left - r.left, b.top - r.top, b.right - r.left, b.bottom - r.top]);
  }
  return out;
}

/** How far the open chrome reaches into the stage from each side, in px: the open rails' right edge, and the card's or the key's tile (the widest, with the gap it stands at). The brain is framed beside it. */
function edges(box: HTMLElement): { left: number; right: number } {
  const r = box.getBoundingClientRect(), rails = document.querySelector<HTMLElement>('.bk-rails:not([data-folded])');
  let right = 0;
  for (const e of document.querySelectorAll<HTMLElement>('#bk-drawer:not([data-leaving]), .bk-key-body:not([hidden])')) right = Math.max(right, (parseFloat(getComputedStyle(e).right) || 0) + e.offsetWidth); // offsetWidth: the card's enter animation moves its box
  return { left: rails && rails.offsetWidth > 0 ? Math.max(0, rails.getBoundingClientRect().right - r.left) : 0, right };
}

// every engine on the stage and its box: one, or two while a new one is built under the old one
const layers = new Map<any, HTMLElement>();
const FADE_MS = 180;
/** `c` has drawn its first frame: it takes the front and every older engine fades out (opacity only) and is taken down. */
function handover(el: HTMLElement, c: any) {
  const box = layers.get(c);
  if (!box) return;
  const old = [...layers.keys()].filter((e) => e !== c), reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  box.style.position = 'relative';
  box.style.zIndex = '';
  for (const e of old) {
    const b = layers.get(e)!;
    layers.delete(e);
    const done = () => { e.destroy(); };
    if (reduced) { done(); continue; }
    b.style.zIndex = '1';
    b.style.pointerEvents = 'none';
    b.animate([{ opacity: 1 }, { opacity: 0 }], { duration: FADE_MS, fill: 'forwards' }).finished.then(done, done);
  }
}

type BkState = ReturnType<typeof bk.get>;

/** Labels keep off the chrome; the overview frames the brain inside the safe margins. */
function useKeepOut(box: RefObject<HTMLDivElement | null>, ctl: RefObject<any>, s: BkState, D: BrainData, hidden: boolean, mesh: unknown) {
  // labels keep off the chrome, and the overview frames the brain inside the safe margins: told again when the card opens, the window or any piece of chrome changes size
  // (the key opening, the rails folding) or the stage shows
  useEffect(() => {
    const el = box.current!, tell = () => {
      if (el.clientWidth <= 0) return;
      ctl.current?.setKeepOut(overlays(el));
      ctl.current?.setSafe(stageSafe(el.clientWidth, bk.get().full, edges(el)));
    };
    const ro = new ResizeObserver(tell);
    ro.observe(el);
    for (const c of document.querySelectorAll(CHROME)) ro.observe(c);
    // the key opening or folding (it sets --bk-leg-h on the stage, Legend.tsx) moves the dock and the key's tile
    const mo = new MutationObserver(tell);
    mo.observe(el.closest('.bk') ?? el, { attributes: true, attributeFilter: ['style'] });
    tell();
    return () => { ro.disconnect(); mo.disconnect(); };
  }, [D, s.sel, s.full, s.view, hidden, mesh]); // mesh: the engine may be made after the first run
}

/** The filter and the key's chips light their matches, and the filter frames them. */
function useHighlight(ctl: RefObject<any>, hits: ReturnType<typeof useHits>, s: BkState, D: BrainData) {
  // the filter and the key's chips light their matches (the rest dims) and the filter also frames them: the camera flies to show the matches together, and
  // back to the whole brain when the filter clears (unless something is picked); the websites are the stem's ids, no memory's
  const framed = useRef(false);
  useEffect(() => {
    const c = ctl.current;
    if (!c) return;
    if (!hits) {
      c.highlight(null);
      if (framed.current && !bk.get().sel) c.overview();
      framed.current = false;
      return;
    }
    const ids: string[] = [];
    if (s.layer === 'sites') for (const id of D.m.blob?.nodes.ids ?? []) { if (!D.m.pages.has(id)) ids.push(id); }
    else for (let i = 0; i < hits.length; i++) if (hits[i]) ids.push(D.L.ids[i]);
    const frame = !!(s.q.trim() || s.state) && s.layer !== 'sites' && !bk.get().sel;
    c.highlight(ids, frame);
    framed.current ||= frame;
  }, [hits, s.layer, s.q, s.state, D]);
}

/** What is picked elsewhere: the engine goes there. */
function useSyncSelection(ctl: RefObject<any>, s: BkState, D: BrainData) {
  // what is picked, from anywhere but the stage: the engine goes there (it says nothing back for a call it was given)
  useEffect(() => {
    const c = ctl.current, sel = s.sel;
    if (!c) return;
    if (!sel) { if (c.selected || c.focused) c.overview(); return; }
    if (sel.kind === 'cluster') { if (c.focused !== sel.id || c.selected) c.focusCluster(sel.id); return; }
    if (c.selected !== sel.id) c.explore(sel.id);
  }, [s.sel, D]);
}

/** The full view: focus and the announcements. */
function useFullView(host: RefObject<HTMLDivElement | null>, s: BkState) {
  // the full view (E): the stage fills the window, the sidebar behind it is inert; focus moves onto the stage when it opens, and a screen reader hears both ways
  const fullSeen = useRef(false);
  useEffect(() => {
    if (s.full === fullSeen.current) return;
    fullSeen.current = s.full;
    if (s.full) {
      if (!document.activeElement?.closest('.bk')) host.current?.querySelector<HTMLElement>('[role=application]')?.focus();
      announceLater(t('Full view. Esc leaves.'));
    } else announceLater(t('Left the full view.'));
  }, [s.full]);
}

/** The ring on each page an AI app asked for (live only). */
function useReadRings(ctl: RefObject<any>, latest: RefObject<BrainData>, hidden: boolean) {
  // an AI app asked Keepfold for pages: each is ringed once (the engine keeps a still ring under reduced motion). Live only, read from the X-ray while the stage shows; the first look
  // only sets the line, so nothing from before the page opened rings
  useEffect(() => {
    if (!LIVE || hidden) return;
    let dead = false, line = '';
    const look = () => {
      if (document.hidden) return;
      dapi('/api/xray').then((x) => {
        const asks = asksOf(x, (id) => latest.current.m.pages.has(id)), fresh = line ? asks.filter((a) => a.ts > line) : [];
        if (asks.length && asks[0].ts > line) line = asks[0].ts;
        if (!dead && fresh.length) ctl.current?.read(fresh.flatMap((a) => a.titles.map((p) => p.id)));
      }, () => {});
    };
    look();
    const timer = setInterval(look, 30000);
    document.addEventListener('visibilitychange', look); // the window shows again: read at once, as Home's AI activity does
    return () => { dead = true; clearInterval(timer); document.removeEventListener('visibilitychange', look); };
  }, [hidden]);
}

/** Topics hidden for a shared screen, and the slicing slab. */
function useFilters(ctl: RefObject<any>, s: BkState, D: BrainData) {
  // topics hidden for a shared screen are off the stage (the engine's filter), and a picked page or topic of one lets go; the slicing slab keeps one band bright
  useEffect(() => {
    const c = ctl.current, off = new Set(s.hide);
    if (!c) return;
    c.setFilter(off.size ? (p: any) => !off.has(p.cluster) : null);
    const sel = bk.get().sel, at = !sel || sel.kind === 'site' ? undefined : sel.kind === 'cluster' ? sel.id : D.m.pages.get(sel.id)?.cluster;
    if (at && off.has(at)) unpick();
  }, [s.hide, D]);
  useEffect(() => { ctl.current?.setSlab(s.slab ? s.slab.axis : null, s.slab?.pos ?? 0); }, [s.slab, s.look, D]);
}

/** The Memory lens (R) and the look quality: the engine's Memory mode and render tier. */
function useLens(ctl: RefObject<any>, s: BkState, D: BrainData) {
  // the Memory lens (R) and the look quality: the engine's Memory mode and render tier; a mode the learner chose on the stage (M, G) is left alone while the lens is off
  useEffect(() => { const c = ctl.current; if (c && (c.mode === 'memory') !== s.lens) c.setMode(s.lens ? 'memory' : 'activity'); }, [s.lens, D]);
  useEffect(() => { ctl.current?.setStyle({ quality: s.look }); }, [s.look, D]);
}

/** Leaving the page takes the engine (and any older one still fading) down. */
function useTeardown(ctl: RefObject<any>, setTip: (t: null) => void) {
  // leaving the page takes the engine (and any older one still fading) down
  useEffect(() => () => {
    const c = ctl.current;
    if (c) seen = { camera: c.camera, galaxy: c.view() === 'galaxy' };
    for (const e of [...layers.keys()]) { e.destroy(); layers.delete(e); }
    ctl.current = null;
    setTip(null);
  }, []);
}

/** One line for a screen reader when something is picked. */
function useAnnouncePick(s: BkState, D: BrainData, hidden: boolean) {
  // one line for a screen reader when something is picked
  useEffect(() => {
    const sel = s.sel;
    if (!sel || hidden) return;
    const title = sel.kind === 'site' ? sel.title : sel.kind === 'cluster' ? D.L.clusters[D.clusterAt.get(sel.id) ?? -1]?.title : D.pages[D.at.get(sel.id) ?? -1]?.title;
    if (title) announceLater(t('Selected {title}.', { title: String(title) }));
  }, [s.sel, D, hidden]);
}

export default function Stage3D({ D, hidden }: { D: BrainData; hidden: boolean }) {
  const s = useStore(bk);
  const box = useRef<HTMLDivElement>(null), host = useRef<HTMLDivElement>(null), ctl = useRef<any>(null);
  const [tip, setTip] = useState<{ id: string; x: number; y: number; site?: any } | null>(null);
  const hits = useHits(D), galaxy = galaxyOf(s.view), mesh = useMesh(D.m.blob);
  const latest = useRef(D); // the engine's callbacks read the newest data, though the engine is made for one blob
  latest.current = D;

  // the engine, made for one brain blob (a new one is made when the blob or its mesh changes, never for a poll that only touched pages). A new one is built on a
  // second box under the old one, starts where the old camera is, and takes over at its first frame: the old fades out over 180 ms (at once under reduced motion)
  useEffect(() => {
    const eng = engine(), el = host.current!, D = latest.current, prev = ctl.current;
    if (mesh === null) return; // the mesh is on its way: the next render makes the engine (false: it could not be fetched, so the mount throws and the map shows)
    let c: any, deep = false; // deep: the engine showed a picked page or region, so a bare overview now means it let go
    try {
      c = eng.mount(el, {
        brain: mesh ? { ...D.m.blob, mesh } : D.m.blob, pages: freshOf(D, enginePages(D.m)), today: D.m.day, colors: COLORS, archive: true, view: galaxy ? 'galaxy' : 'brain',
        mode: bk.get().lens ? 'memory' : 'activity', style: { quality: bk.get().look },
        camera: prev ? prev.camera : seen && seen.galaxy === galaxy ? seen.camera : undefined,
        onFrame() { handover(el, c); },
        onHover(n: any, pos: any) { setTip(!n || !pos ? null : { id: String(n.id), x: pos.x, y: pos.y, site: n.kind === 'site' ? n : undefined }); },
        onSelect(n: any) {
          if (!n) return;
          const cur = bk.get().sel;
          if (cur?.id === n.id) return;
          pick(n.kind === 'site' ? { kind: 'site', id: String(n.id), title: String(n.title), words: siteWords(n) } : { kind: 'page', id: String(n.id) });
        },
        onCluster(l: any) { if (l && latest.current.clusterAt.has(String(l.id)) && bk.get().sel?.id !== l.id) pick({ kind: 'cluster', id: String(l.id) }); },
        onCrumbs(cr: any[]) { if (cr.length > 1) deep = true; else if (deep) { deep = false; unpick(); } }, // Esc, 0 or the first crumb on the stage: the card goes too
        onSpin(on: boolean) { if (on !== brainLook.get().spin) setBrainLook({ spin: on }); }, // the engine's own S key says it too
        onMode(m: string) { if ((m === 'memory') !== bk.get().lens) bk.set({ lens: m === 'memory' }); }, // the engine's own R key (the stage focused) says it too
        onView(v: string) { if (v !== 'galaxy' && galaxyOf(bk.get().view)) bk.set({ view: 'brain' }); }, // the engine lost WebGL2: it fell back to the brain
      });
    } catch (err) {
      console.warn('brain: could not mount, showing the map', err);
      h3.set({ failed: true });
      return;
    }
    ctl.current = c;
    (el as HTMLElement & { kfBrain?: any }).kfBrain = c; // for the tests: the controller of the engine
    const box = el.lastElementChild as HTMLElement;
    layers.set(c, box);
    if (prev) Object.assign(box.style, { position: 'absolute', inset: '0', zIndex: '0' }); // under the old one until it has drawn
    // the view it starts in is read once: a later switch is the effect below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [D.m.blob, mesh]); // eslint-disable-line react-hooks/exhaustive-deps -- D is read through `latest`

  useTeardown(ctl, setTip);
  // the brain and the galaxy are two looks of one engine: the pages morph and the camera flies
  useEffect(() => { ctl.current?.setView(galaxy ? 'galaxy' : 'brain'); }, [galaxy, D]);
  useLens(ctl, s, D);
  useFilters(ctl, s, D);
  useReadRings(ctl, latest, hidden);
  useFullView(host, s);
  useSyncSelection(ctl, s, D);
  useHighlight(ctl, hits, s, D);
  useKeepOut(box, ctl, s, D, hidden, mesh);
  useAnnouncePick(s, D, hidden);

  // the zoom pill presses the keys the engine already answers to (it owns the camera)
  const press = (key: string) => host.current?.querySelector<HTMLElement>('[role=application]')?.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
  const w = box.current?.clientWidth ?? 0, i = tip && !tip.site ? D.at.get(tip.id) : undefined;
  return (
    <div className="bk-stage3d bk-view" ref={box} hidden={hidden} data-look={galaxy ? 'galaxy' : 'brain'}>
      <div className="brain-host" ref={host} />
      {tip && i !== undefined && <HoverCard D={D} i={i} x={tip.x} y={tip.y} w={w} />}
      {tip?.site && <SiteTip n={tip.site} x={tip.x} y={tip.y} w={w} />}
      {!D.L.n && <p className="bk-none">{t('No memories yet. Run /keepfold learn in Claude to start one.')}</p>}
      <StageRail D={D} zoom={{ in: () => press(KEY.in), out: () => press(KEY.out), fit: () => { unpick(); press(KEY.fit); }, fitWord: t('Fit the whole brain') }} />
    </div>
  );
}
