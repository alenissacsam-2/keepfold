import { announceLater, toast } from '../../feedback';
import { createStore } from '../../store';
import { t, tn } from '../../i18n';
import { dapi } from '../api';
import { clearLens, lens, type ReadRow } from '../brainBus';
import { palette, pushLayer } from '../layers';
import { fmtDay, fmtMonth, isDay } from '../home/model';
import { LIVE } from '../mode';
import { route, show } from '../route';
import { search } from '../search';
import { dash, type Home } from '../store';
import { enginePages, KGROUPS, kindGroup, modelOf, siteWords, STATES, topPagesOf, type Model } from './model';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The brain engine's host. One `div.brain-host` is made once, outside React; the engine
// (window.KeepfoldBrain, src/keepfold/assets/brain3d.js) mounts into it, runs its own render loop,
// and React never renders inside it. `placeBrain(slot)` moves the host between Home's slot and the
// Brain tab's; the engine is not mounted again (a mount again only for a new blob). What React shows
// of the engine's state is the `bs` store, written by the engine's callbacks.
type Ctl = any;
export const engine = (): any => (window as any).KeepfoldBrain;

// What the engine draws with (S-8): the stage, the eye on it and the states by lightness. The topics'
// own colours come from the blob (D2e), each on one of the eight data slots.
export const COLORS = {
  stage: '#050505', node: '#f6f2ea', label: '#f6f2ea', grow: '#e2492b', read: '#e2492b', grey: '#5e584e',
  state: { solid: '#f6f2ea', learning: '#b9b1a1', needs_refresh: '#8f8676' },
};

export type Info = { linked: string[]; similar: string[]; hiddenLinks: number; beacons: string[] };
export type Pick = { id: string; site: boolean; info: Info; node?: any };
export type View = '3d' | '2d' | 'list';
/** What the view switch offers, in its order: the 3D stage twice (the brain, the galaxy: two looks of one engine), then the map and the List. */
export type Choice = View | 'galaxy';
export const VIEW_WORDS: [Choice, string][] = [['3d', t('3D brain')], ['galaxy', t('Galaxy')], ['2d', t('2D map')], ['list', t('List')]];

export const bs = createStore({
  failed: false, // no 3D: no blob, no engine, or the mount threw
  mounted: 0, // counts the mounts, so a part reads the controller again
  mode: 'activity', spin: false, alive: false, today: null as { n: number; at: number } | null,
  hasStem: false, atStem: false, style: {} as Record<string, any>, lobe: null as string | null,
  tip: null as { x: number; y: number; id: string } | null,
  pick: null as Pick | null, crumbs: [] as string[],
  lobePick: null as string | null, // a topic picked (outline, or its name on the stage): the topic inspector
  archive: true, spread: 0, growth: null as string | null,
  view: '3d' as View, where: null as null | 'home' | 'brain',
  engineView: 'brain' as 'brain' | 'galaxy', // the 3D stage's look on the Brain tab (Home's brain is always the brain)
  galaxy: false, // the engine can draw the galaxy (WebGL2)
  full: false, drawer: false, // the full view of the 3D stage, and its filter drawer
  live: '',
});
// the Find box's text and the filter chips (filters apply to all three views; websites are never filtered)
// `text` is what the Find boxes show (typed now), `q` what the brain looks for (a moment later), `note` what the search found
export const bf = createStore({ kinds: new Set<string>(KGROUPS.map(([k]) => k)), states: new Set<string>(STATES), q: '', text: '', note: '', hits: null as Set<string> | null });

let brain: Ctl | null = null;
let host: HTMLElement | null = null;
const slots: { home: HTMLElement | null; brain: HTMLElement | null } = { home: null, brain: null };
export const ctl = (): Ctl | null => brain;
export const hostEl = (): HTMLElement | null => host;

/* ---- the stage's own overlays ---- */
// The boxes the engine keeps its labels off: the stage title and, in the full view, the key strip. Told to the engine in the
// engine's own box coordinates whenever one of them (or the stage) changes size or place.
const KEEP_OUT = ['.stage-title', '.full-hints'], KEEP_PAD = 8;
/** The box of an element's text, not of its block (the title's lines are blocks as wide as the stage). */
function textBox(el: Element): DOMRect | null {
  const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), range = document.createRange();
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (!n.textContent?.trim()) continue;
    range.selectNodeContents(n);
    const r = range.getBoundingClientRect();
    if (r.width && r.height) { x0 = Math.min(x0, r.left); y0 = Math.min(y0, r.top); x1 = Math.max(x1, r.right); y1 = Math.max(y1, r.bottom); }
  }
  return x0 < x1 ? new DOMRect(x0, y0, x1 - x0, y1 - y0) : null;
}
export function syncKeepOut() {
  const box = host?.querySelector('[role=application]');
  if (!brain || !box || typeof brain.setKeepOut !== 'function') return;
  const b = box.getBoundingClientRect(), rects: number[][] = [];
  for (const sel of KEEP_OUT) {
    const el = document.querySelector(sel), r = el && textBox(el);
    if (r) rects.push([r.left - b.left - KEEP_PAD, r.top - b.top - KEEP_PAD, r.right - b.left + KEEP_PAD, r.bottom - b.top + KEEP_PAD]);
  }
  brain.setKeepOut(rects);
}
/** Keep the engine told while `el` (an overlay) is on the stage; the returned function stops and tells it the overlay is gone. */
export function watchKeepOut(el: Element): () => void {
  const ro = new ResizeObserver(syncKeepOut);
  ro.observe(el);
  window.addEventListener('resize', syncKeepOut);
  document.fonts?.addEventListener('loadingdone', syncKeepOut); // the title's serif arrives after the first paint and changes its width
  syncKeepOut();
  return () => {
    ro.disconnect();
    window.removeEventListener('resize', syncKeepOut);
    document.fonts?.removeEventListener('loadingdone', syncKeepOut);
    queueMicrotask(syncKeepOut);
  };
}
const home = (): Home | null => dash.get().home;
const model = (): Model | null => { const h = home(); return h ? modelOf(h) : null; };
const frames = (n: number) => new Promise<void>((r) => { const f = (k: number) => (k ? requestAnimationFrame(() => f(k - 1)) : r()); f(n); });

/** Say a line: in the Brain tab through its own live region, elsewhere through the page's (a hidden region says nothing). */
export function say(msg: string) {
  if (route.get().current === 'brain') {
    bs.set({ live: '' });
    setTimeout(() => bs.set({ live: msg }), 30);
  } else announceLater(msg);
}

/* ---- Look: only the keys that differ from the default are kept ---- */
const STYLE_KEY = 'keepfold.brain.style';
const schema = (): any[] => (Array.isArray(engine()?.STYLE_SCHEMA) && Array.isArray(engine()?.PRESETS) ? engine().STYLE_SCHEMA : []);
export const hasStyle = () => schema().length > 0;
const same = (a: unknown, b: unknown) => (typeof a === 'number' && typeof b === 'number' ? Math.abs(a - b) < 1e-6 : a === b);
function savedStyle() {
  const out = Object.assign({}, engine().DEFAULT_STYLE);
  try {
    const s = JSON.parse(localStorage.getItem(STYLE_KEY) || 'null');
    if (s && typeof s === 'object' && !Array.isArray(s)) for (const f of schema()) if (f.key in s) out[f.key] = s[f.key];
  } catch { /* storage blocked or bad JSON: the default */ }
  return out;
}
function saveStyle(s: Record<string, any>) {
  const diff: Record<string, any> = {};
  for (const f of schema()) if (f.key in s && !same(s[f.key], engine().DEFAULT_STYLE[f.key])) diff[f.key] = s[f.key];
  try {
    if (Object.keys(diff).length) localStorage.setItem(STYLE_KEY, JSON.stringify(diff));
    else localStorage.removeItem(STYLE_KEY);
  } catch { /* not kept */ }
}
export function setStyle(partial: Record<string, any>) {
  if (!brain) return;
  brain.setStyle(partial);
  bs.set({ style: brain.style });
}

/* ---- mounting ---- */
type Keep = { camera?: any; mode?: string; style?: any; view?: string } | undefined;
let growClicked = new Set<string>();
const GROWTH = () => engine()?.GROWTH;
const SEEN_KEY = 'keepfold.brain.seenAt';
const store = () => { try { return window.localStorage; } catch { return null; } };

function syncFromBrain() {
  if (!brain) return;
  const galaxy = brain.renderer === 'webgl2';
  bs.set({ hasStem: !!brain.hasStem, atStem: !!brain.atStem, spin: !!brain.spin, alive: !!brain.alive, mode: brain.mode, lobe: brain.focused ?? null,
    galaxy, engineView: galaxy ? bs.get().engineView : 'brain' });
}

function mount(keep?: Keep): Ctl | null {
  const h = home(), m = h && modelOf(h), eng = engine();
  if (!h || !m || !m.blob || !eng || typeof eng.mount !== 'function' || !host) return null;
  const t0 = performance.now();
  try {
    brain = eng.mount(host, {
      brain: m.blob, pages: enginePages(m), today: m.day, camera: keep?.camera, mode: keep?.mode, colors: COLORS, view: keep?.view,
      style: hasStyle() ? keep?.style || savedStyle() : undefined, keyHelp: hasStyle() ? t('L opens Look.') : '',
      onHover(n: any, pos: any) {
        if (!n || !pos) { if (bs.get().tip) bs.set({ tip: null }); return; }
        bs.set({ tip: { x: pos.x, y: pos.y, id: n.id } });
      },
      onSelect(n: any, info: any) {
        if (!n) { if (bs.get().pick) bs.set({ pick: null }); return; }
        growClicked.add(n.id); // a chosen page stops its faint growth glow
        if (info) {
          bs.set({ lobePick: null, pick: { id: n.id, site: n.kind === 'site', info: { linked: info.linked || [], similar: info.similar || [], hiddenLinks: info.hiddenLinks || 0, beacons: info.beacons || [] }, node: n } });
          const p = modelOf(home()!).pages.get(n.id);
          if (p) {
            const lobe = modelOf(home()!).clusters.get(p.cluster ?? '');
            {
              const links = tn(info.linked.length + (info.hiddenLinks || 0), '{n} link', '{n} links'), similar = (info.similar || []).length;
              say(lobe ? t('Selected {title}, {kind} in {topic}: {links}, {similar} similar.', { title: p.title, kind: p.kind, topic: lobe.title, links, similar }) : t('Selected {title}, {kind}: {links}, {similar} similar.', { title: p.title, kind: p.kind, links, similar }));
            }
          } else say(t('Selected {title}, {words}.', { title: n.title, words: siteWords(n).join(', ') }));
        }
      },
      onToday(st: any) { bs.set({ today: st ? { n: st.n, at: st.at } : null }); if (st) say(st.at >= 0 ? t('{at} of {n}', { at: st.at + 1, n: st.n }) : t('{n} today', { n: st.n })); },
      onLens() { clearLens(); }, // Esc in the brain, or Today, ended the lens
      onCluster(c: any) { bs.set({ lobe: c ? c.id : null }); },
      onLobe(c: any) { if (c) { bs.set({ lobePick: c.id, pick: null }); say(t('{title}: {pages}.', { title: c.title, pages: tn(c.count, '{n} page', '{n} pages') })); } },
      onMode(mode: string) { bs.set({ mode }); },
      onView(v: 'brain' | 'galaxy') { bs.set({ engineView: v }); }, // the engine fell back to the brain (no WebGL2 any more)
      onSpin(on: boolean) { bs.set({ spin: !!on }); },
      onAlive(on: boolean) { bs.set({ alive: !!on }); },
      onStyle(s: any) { saveStyle(s); bs.set({ style: s }); },
      onCrumbs(c: any[]) {
        syncFromBrain();
        const words = (c || []).map((x) => (typeof x === 'string' ? x : x && (x.label || x.title))).filter(Boolean).map((w) => (w === 'Brain' ? t('Brain') : w)); // the engine's root crumb is English
        bs.set({ crumbs: words });
        if (words.length) say(words.join(' › '));
      },
    });
  } catch (err) {
    if (window.console) console.warn('brain: could not mount, showing the 2D map', err);
    host.remove();
    host = null;
    brain = null;
    bs.set({ failed: true, view: bs.get().view === '3d' ? '2d' : bs.get().view });
    return null;
  }
  (host as any).kfBrain = brain; // for the tests: the controller of the one engine
  document.body.dataset.brainMs = String(Math.round(performance.now() - t0));
  document.body.dataset.brainRenderer = brain.renderer;
  syncFromBrain();
  bs.set({ style: brain.style || {}, mounted: bs.get().mounted + 1, tip: null, pick: null, lobePick: null, today: null });
  syncKeepOut();
  applyFilter();
  faintToday();
  return brain;
}

/** The engine, mounted on first use into the one host. Null when there is no 3D here. */
function ensure(first: HTMLElement, keep?: Keep): Ctl | null {
  if (brain) return brain;
  if (bs.get().failed) return null;
  const m = model();
  if (!m || !m.blob || !engine()) {
    bs.set({ failed: true, view: bs.get().view === '3d' ? '2d' : bs.get().view });
    return null;
  }
  if (!host) {
    host = document.createElement('div');
    host.className = 'brain-host';
    // brain3d.js owns the other keys on the stage; L is the page's
    host.addEventListener('keydown', (e) => {
      if (hasStyle() && !e.ctrlKey && !e.metaKey && !e.altKey && (e.key === 'l' || e.key === 'L')) {
        e.preventDefault();
        openLook(true);
      }
    });
  }
  if (host.parentNode !== first) first.append(host);
  return mount(keep);
}

/** Put the brain in a slot (Home's or the Brain tab's). */
export function placeBrain(slot: HTMLElement, where: 'home' | 'brain') {
  slots[where] = slot;
  const h = home();
  if (!h) return;
  if (!ensure(slot)) return;
  if (host!.parentNode !== slot) slot.append(host!);
  bs.set({ where });
  brain.setView(where === 'brain' ? bs.get().engineView : 'brain', true); // Home's brain is the brain, the tab's has the look the switch chose
  brain.setArchive(where === 'brain' && bs.get().archive); // the unsorted-chat ring stays off on Home
  brain.resize();
  syncKeepOut();
  if (where === 'home') growCheck();
}
export const slotGone = (where: 'home' | 'brain', el: HTMLElement) => {
  if (slots[where] === el) slots[where] = null;
  if (host && host.parentNode === el) host.remove(); // the slot is going: the next one to ask takes the host
};

/* ---- the growth moment (Home) and today's faint glow ---- */
let seenMem: string | null = null;
let growWait = false;
let faintTimer = 0;
function growCheck(): any {
  const m = model(), G = GROWTH();
  if (!brain || !G || !m || !m.blob || !host) return null;
  if (route.get().current !== 'home' || host.parentNode !== slots.home) return null; // the Home brain only
  if (document.hidden) { growWait = true; return null; } // played when the window shows again
  growWait = false;
  const added = m.blob.nodes.added || {}, kept = G.read(store(), SEEN_KEY);
  const seen = kept && (!seenMem || kept > seenMem) ? kept : seenMem;
  const p = G.pending(added, seen, (id: string) => brain.shows(id), new Date().toISOString());
  if (p.newest && p.newest !== seen) { seenMem = p.newest; G.write(store(), SEEN_KEY, p.newest); }
  const got = p.ids.length ? brain.grow(p.ids) : null;
  if (got) say(t('The brain grew: {labels}.', { labels: got.labels.join(', ') }));
  return got;
}
document.addEventListener('visibilitychange', () => { if (!document.hidden && growWait) growCheck(); });
function faintToday() {
  const m = model(), G = GROWTH();
  if (!brain || !G || !m || !m.blob) return;
  const mid = new Date();
  mid.setHours(0, 0, 0, 0);
  brain.faint(G.since(m.blob.nodes.added, mid.getTime(), growClicked));
  clearTimeout(faintTimer);
  faintTimer = window.setTimeout(faintToday, Math.max(1000, mid.getTime() + 864e5 - Date.now() + 1000));
}

/* ---- a new blob: the brain is mounted again where it was (at most once every 2 s, never under a pointer or a flight) ---- */
let remountIds: string[] | null = null, remountAt = 0, remountTimer = 0, popTimer = 0;
function remountBrain(added?: string[]) {
  remountIds = (remountIds || []).concat(added || []);
  clearTimeout(remountTimer);
  if (!brain) { remountIds = null; return; } // not mounted yet: it mounts the new blob
  const wait = brain.busy ? 250 : remountAt + 2000 - Date.now();
  if (wait > 0) { remountTimer = window.setTimeout(() => remountBrain(), wait); return; }
  remountAt = Date.now();
  const ids = remountIds, old = brain;
  remountIds = null;
  const keep = { camera: old.camera, mode: old.mode, style: old.style, view: old.view(), selected: old.selected, spin: old.spin, growth: old.growth,
    focused: old.focused, atStem: old.atStem, today: old.todayIds, lensCam: old.lensCam };
  bs.set({ tip: null });
  old.destroy();
  brain = null;
  const where = host && host.parentNode === slots.brain ? 'brain' : 'home';
  if (!mount(keep)) return;
  brain.setArchive(where === 'brain' && bs.get().archive);
  if (keep.growth) brain.setGrowth(keep.growth);
  if (keep.focused) brain.refocus(keep.focused);
  if (keep.selected) brain.reselect(keep.selected);
  if (keep.spin) brain.setSpin(true);
  if (bs.get().spread && brain.setLobeSpread) brain.setLobeSpread(bs.get().spread / 100); // the slider keeps its place
  if (keep.atStem) brain.atStem = true;
  if (keep.today) brain.today(keep.today, keep.selected, true);
  const l = lens.get().id;
  if (l) { if (model()?.ids.has(l)) applyLens(l, true, keep.lensCam); else clearLens(); }
  syncFromBrain();
  applyFind();
  // new pages: the growth moment on Home; elsewhere (or nothing new to this viewer) they pop for 3 s
  if (!growCheck() && ids && ids.length) {
    brain.highlight(ids);
    clearTimeout(popTimer);
    popTimer = window.setTimeout(() => { if (brain) applyFind(); }, 3000);
  }
}
let lastBlob: unknown = undefined;
dash.sub(() => {
  const h = dash.get().home;
  const blob = h ? h.brain : undefined;
  if (lastBlob === undefined) { lastBlob = blob; return; }
  if (blob === lastBlob) return;
  const was = new Set<string>((lastBlob as any)?.nodes?.ids ?? []);
  lastBlob = blob;
  const now: string[] = (blob as any)?.nodes?.ids ?? [];
  if (h) { const l = lens.get().id; if (l && !modelOf(h).ids.has(l)) clearLens(); }
  remountBrain(now.filter((id) => !was.has(id)));
});

/* ---- filters, the Find box, modes ---- */
export function applyFilter() {
  if (!brain) return;
  const { kinds, states } = bf.get();
  const all = kinds.size === KGROUPS.length && states.size === STATES.length;
  brain.setFilter(all ? null : (n: any) => n.kind === 'site' || (kinds.has(n.group) && (n.kind !== 'concept' || states.has(n.state))));
}
export function toggleKind(k: string) {
  const s = new Set(bf.get().kinds);
  if (s.has(k)) s.delete(k); else s.add(k);
  bf.set({ kinds: s });
  applyFilter();
}
export function toggleState(k: string) {
  const s = new Set(bf.get().states);
  if (s.has(k)) s.delete(k); else s.add(k);
  bf.set({ states: s });
  applyFilter();
}
export function resetFilters() {
  bf.set({ kinds: new Set(KGROUPS.map(([k]) => k)), states: new Set(STATES) });
  applyFilter();
}
/** The Find box's matches lit in the brain (an empty box: none); its message. */
export function applyFind(): string {
  const h = home(), q = bf.get().q.trim();
  if (!q || !h) { brain?.highlight(null); bf.set({ hits: null }); return ''; }
  const hits = search(h, q).map((x) => x.h.p.id);
  brain?.highlight(hits);
  bf.set({ hits: new Set(hits) });
  return hits.length ? tn(hits.length, '{n} page lit', '{n} pages lit') : t('No pages match "{q}".', { q });
}
export function setFind(q: string): string {
  bf.set({ q, text: q });
  const note = applyFind();
  bf.set({ note });
  return note;
}
/** Typing in a Find box (the rail's or the full view's): the box follows at once, the search a moment later. */
let findTimer = 0;
export function typeFind(v: string) {
  bf.set({ text: v });
  clearTimeout(findTimer);
  findTimer = window.setTimeout(() => { const msg = setFind(v); if (msg) say(msg); }, 160);
}
export const setMode = (m: string) => { brain?.setMode(m); };
export const setSpin = (on: boolean) => { brain?.setSpin(on); };
export const setAlive = (on: boolean) => { brain?.setAlive(on); };
export function setArchive(on: boolean) { bs.set({ archive: on }); brain?.setArchive(on); }
export function setSpread(v: number) {
  bs.set({ spread: v });
  brain?.setLobeSpread?.(v / 100);
}
export function toggleStem() {
  if (!brain) return;
  const on = brain.stem();
  say(on ? t('Showing the websites in the brain stem.') : t('Back to the whole brain.'));
  syncFromBrain();
}
export function todayStep(d: number) { brain?.todayStep(d); }
/** Today: all of the day's work, or leave it. */
export function toggleToday() {
  const m = model();
  if (!brain || !m) return;
  if (brain.todayIds) { brain.overview(); say(t('Left Today.')); return; }
  // the feed's today (taught, tested, asked, added, chats) and every page the owner saved today, newest first;
  // already privacy-filtered. A chat the import brought in today counts only when the chat is from today (or undated)
  const h = m.home, day = m.day;
  const mine = new Set<string>((h.today_ids as string[]) || []);
  const d = (p: any) => String(p.date || p.updated || '');
  const saved = h.pages.filter((p) => mine.has(p.id)).sort((a, b) => (d(b) > d(a) ? 1 : d(b) < d(a) ? -1 : 0)).map((p) => p.id);
  const fresh = (i: any) => i.kind !== 'chat' || !m.pages.has(i.id) || !m.pages.get(i.id)!.date || m.pages.get(i.id)!.date === day;
  const ids = [...new Set<string>([...(((h.feed && h.feed.today) || []) as any[]).filter(fresh).map((i) => i.id), ...saved])].filter((id) => m.ids.has(id));
  brain.today(ids);
  say(ids.length ? tn(ids.length, 'Showing {n} page from today.', 'Showing {n} pages from today.') : t('Nothing from today yet.'));
}
export function setGrowth(month: string | null) {
  bs.set({ growth: month });
  brain?.setGrowth(month);
}

/* ---- picking ---- */
/** The linked buttons of the inspector: the 3 nearest, and one from another topic. */
export function nearList(m: Model, id: string, info: Info): string[] {
  const own = m.pages.get(id)?.cluster;
  const all = [...new Set([...info.linked, ...info.similar])].filter((x) => m.pages.has(x) && x !== id);
  const near = all.slice(0, 3), other = all.slice(3).find((x) => m.pages.get(x)?.cluster !== own);
  return other ? [...near, other] : near;
}
const localInfo = (m: Model, id: string): Info => {
  const p = m.pages.get(id), links = ((p?.links ?? []) as string[]).filter((x) => m.pages.has(x) && x !== id);
  return { linked: links.slice(0, 12), similar: [], hiddenLinks: Math.max(0, links.length - 12), beacons: [] };
};
export function setPick(id: string, info?: Info) {
  const m = model();
  if (!m) return;
  bs.set({ lobePick: null, pick: { id, site: false, info: info ?? localInfo(m, id) } });
}
export function clearPick() { if (bs.get().pick || bs.get().lobePick) bs.set({ pick: null, lobePick: null }); }
/** Choose a page: in the 3D brain it flies there and lights its neighbourhood; in the 2D map it rings the page and its links. */
export function choose(id: string) {
  const m = model();
  if (!m) return;
  if (bs.get().view === '3d' && brain) {
    const info = brain.explore(id);
    if (info) { setPick(id, info); say(t('Selected {title}.', { title: m.pages.get(id)?.title ?? id })); return; }
  }
  setPick(id);
  const p = m.pages.get(id);
  if (p) say(t('Selected {title}, {kind}.', { title: p.title, kind: p.kind }));
}
export function chooseSite(id: string) {
  const n = brain?.node(id), info = n && brain.explore(id); // the engine returns what it lit; the page draws the inspector
  if (n && info) {
    bs.set({ lobePick: null, pick: { id, site: true, info: { linked: info.linked || [], similar: info.similar || [], hiddenLinks: info.hiddenLinks || 0, beacons: info.beacons || [] }, node: n } });
    say(t('Selected {title}, {words}.', { title: n.title, words: siteWords(n).join(', ') }));
  }
}
/** The 2D map frames a topic (the outline's click) when this counts up. */
export const mapFrame = createStore({ lobe: null as string | null, n: 0 });
export const focusLobe = (id: string | null) => {
  brain?.focusCluster(id);
  bs.set({ lobe: id, lobePick: id, pick: id ? null : bs.get().pick });
  mapFrame.set({ lobe: id, n: mapFrame.get().n + 1 });
};

/** Show the Brain tab's 3D stage with the engine on it; false when there is no 3D (the 2D map shows instead). */
async function toBrain(): Promise<boolean> {
  show('brain');
  setView(bs.get().failed ? '2d' : '3d');
  await frames(2); // the section shows first
  if (bs.get().failed || !slots.brain) return false;
  placeBrain(slots.brain, 'brain');
  return true;
}
/** Frame all the pages of some topics together in the 3D view (the rail's "have no links between them"). */
export async function frameTopics(lobeIds: string[]) {
  const m = model();
  if (!m || !(await toBrain())) return;
  const want = new Set(lobeIds);
  brain.frameIds(m.home.pages.filter((p) => want.has(p.cluster ?? '')).map((p) => p.id));
}
/** Pick a page and fly to it in the 3D view (the List's page button, "Show in brain"). */
export async function showInBrain(id: string) {
  if (!(await toBrain())) { choose(id); return; }
  if (!brain.flyTo(id)) { // filtered out: show everything, then fly
    resetFilters();
    brain.flyTo(id);
  }
  choose(id); // the same flight, lighting its neighbourhood, and the inspector
}
/** Switch the Brain tab's view. 'brain' and 'galaxy' are the 3D stage in that look; '3d' is the stage as it was left (Explore, Show in brain). */
export function setView(v: Choice | 'brain') {
  const stage: View = v === 'brain' || v === 'galaxy' ? '3d' : v;
  const next = stage === '3d' && bs.get().failed ? '2d' : stage;
  if (next !== bs.get().view) bs.set({ view: next });
  if (next === '3d' && (v === 'brain' || (v === 'galaxy' && bs.get().galaxy))) {
    bs.set({ engineView: v });
    if (bs.get().where === 'brain') brain?.setView(v);
  }
  if (next !== '3d' && look.get().open) closeLook();
  if (next !== '3d') setFull(false);
}
/** The choice the switch shows now. */
export const choiceOf = (s: { view: View; engineView: string } = bs.get()): Choice => (s.view === '3d' && s.engineView === 'galaxy' ? 'galaxy' : s.view);
/** The choices this computer can show: no 3D without the engine, no galaxy without WebGL2. */
export const choices = (s = bs.get()) => VIEW_WORDS.filter(([c]) => (c !== '3d' || !s.failed) && (c !== 'galaxy' || (s.galaxy && !s.failed)));
/** The switch from the toolbar or the V key: the new view, said once through the tab's live region. */
export function chooseView(c: Choice) {
  setView(c === '3d' ? 'brain' : c);
  say(t('View: {view}', { view: VIEW_WORDS.find(([k]) => k === c)![1] }));
}
/** V: the next choice in the switch's order. */
export function cycleView() {
  const list = choices(), at = list.findIndex(([c]) => c === choiceOf());
  chooseView(list[(at + 1) % list.length][0]);
}

/* ---- the Focus Lens: a Home row's page and the pages linked with it stay lit, the rest dims ---- */
const LENS_CAP = 40, LENS_FEW = 5;
let lensAdj: Map<string, Set<string>> | null = null, lensAdjFor: Model | null = null;
function lensNear(id: string): Set<string> | never[] {
  const m = model();
  if (!m) return [];
  if (!lensAdj || lensAdjFor !== m) {
    lensAdj = new Map();
    lensAdjFor = m;
    const add = (a: string, b: string) => { if (!lensAdj!.has(a)) lensAdj!.set(a, new Set()); lensAdj!.get(a)!.add(b); };
    for (const p of m.home.pages) {
      if (!m.ids.has(p.id)) continue;
      for (const t of (p.links ?? []) as string[]) if (t !== p.id && m.ids.has(t)) { add(p.id, t); add(t, p.id); }
    }
  }
  return lensAdj.get(id) || [];
}
export const lensCount = createStore({ n: 0 });
function applyLens(id: string, quiet: boolean, cam?: any): boolean {
  const ids = engine().LENS.set(id, lensNear, LENS_CAP, LENS_FEW), got = brain.lens(ids, quiet, cam);
  if (!got) { clearLens(); return false; }
  lensCount.set({ n: Math.max(0, got - 1) });
  return true;
}
let lensOn: string | null = null;
lens.sub(() => {
  const id = lens.get().id;
  if (id === lensOn) return;
  lensOn = id;
  if (!brain) return;
  if (!id) { brain.endLens(); return; }
  if (!model()?.ids.has(id)) { clearLens(); return; }
  if (!applyLens(id, false)) return;
  slots.home?.scrollIntoView?.({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  say(t('Focus: {title}, {pages}.', { title: model()?.pages.get(id)?.title ?? id, pages: tn(lensCount.get().n, '{n} linked page', '{n} linked pages') }));
});

/* ---- Home's rows talk to the brain through brainBus ---- */
document.addEventListener('kf:brain-hover', (e) => { brain?.hoverId((e as CustomEvent).detail ?? null); });
document.addEventListener('kf:brain-show', (e) => { void showInBrain(String((e as CustomEvent).detail)); });
document.addEventListener('kf:brain-state', (e) => {
  show('brain');
  setView('2d');
  bf.set({ states: new Set([String((e as CustomEvent).detail)]) });
  applyFilter();
});

/* ---- an AI app read pages: the brain rings each (id, ts) once; one line to the live region per 10 s ---- */
const READ_SAY_MS = 10000;
const ringed = new Set<string>();
let readsNew: ReadRow[] = [], readsAt = 0, readsTimer = 0;
function sayReads() {
  const m = model(), rows = readsNew;
  readsNew = [];
  readsAt = Date.now();
  if (!m || !rows.length) return;
  const n = new Map<string, number>();
  for (const r of rows) { const c = m.pages.get(r.id)?.cluster; if (c) n.set(c, (n.get(c) ?? 0) + 1); }
  const top = [...n].sort((a, b) => b[1] - a[1])[0]?.[0], topic = top ? m.clusters.get(top)?.title : '';
  const pages = tn(rows.length, '{n} page', '{n} pages');
  say(topic ? t('{app} read {pages} about {topic}.', { app: rows[0].app, pages, topic }) : t('{app} read {pages}.', { app: rows[0].app, pages }));
}
document.addEventListener('kf:brain-reads', (e) => {
  const fresh = ((e as CustomEvent).detail as ReadRow[]).filter((r) => !ringed.has(r.id + '@' + r.ts));
  if (!fresh.length) return;
  if (ringed.size > 500) ringed.clear();
  for (const r of fresh) ringed.add(r.id + '@' + r.ts);
  brain?.read(fresh.map((r) => r.id));
  readsNew.push(...fresh);
  if (readsTimer) return;
  readsTimer = window.setTimeout(() => { readsTimer = 0; sayReads(); }, Math.max(0, readsAt + READ_SAY_MS - Date.now()));
});

/* ---- Look (a popover on the Brain tab; L in the brain opens it) ---- */
export const look = createStore({ open: false, from: null as HTMLElement | null });
export function openLook(fromBrain = false) {
  if (!hasStyle() || !brain) return;
  setFull(false); // Look is the toolbar's popover: the full view gives way to it
  const a = document.activeElement;
  look.set({ open: true, from: a instanceof HTMLElement ? a : null });
  if (fromBrain) bs.set({ tip: null });
}
export const closeLook = () => look.set({ open: false });
// Look belongs to the 3D view of the Brain tab: leaving either lets it go
route.sub(() => { if (route.get().current !== 'brain' && look.get().open) closeLook(); });

/* ---- Full view: the 3D stage as a fixed overlay over the page, with a search at the top, the filters in a drawer and the keys at the bottom ---- */
// What is behind the overlay is inert while it is open, so Tab does not walk into hidden controls; the live regions stay readable.
const KEEP = '[aria-live], [role=status], [role=alert], [data-full-keep]';
let behind: HTMLElement[] = [];
function inertBehind(on: boolean) {
  for (const e of behind) e.inert = false;
  behind = [];
  const stage = document.querySelector('.brain-stagewrap');
  if (!on || !stage) return;
  for (let n: Element | null = stage; n && n !== document.body; n = n.parentElement) {
    for (const e of n.parentElement?.children ?? []) {
      if (e !== n && e instanceof HTMLElement && !e.inert && !e.matches(KEEP) && !e.querySelector(KEEP)) { e.inert = true; behind.push(e); }
    }
  }
}
const focusEl = (sel: string) => document.querySelector<HTMLElement>(sel)?.focus();
/** Enter or leave the full view. Entering puts focus on the stage; leaving (`back`) puts it on the toolbar's button. */
export function setFull(on: boolean, back = true) {
  const s = bs.get();
  if (on === s.full || (on && (s.view !== '3d' || s.failed || !brain || route.get().current !== 'brain'))) return;
  if (!on) setDrawer(false);
  bs.set({ full: on });
  requestAnimationFrame(syncKeepOut); // the stage changes shape with the next layout
  inertBehind(on);
  bs.set({ tip: null });
  if (on) focusEl('.brain-host [role=application]');
  else if (back) focusEl('#brain-full');
  say(on ? t('Full view. Esc leaves.') : t('Left the full view.'));
}
export const toggleFull = () => setFull(!bs.get().full);
let dropDrawer: (() => void) | null = null;
/** The filter drawer of the full view: Esc closes it first and focus goes back to its button. */
export function setDrawer(on: boolean, back = false) {
  if (on === bs.get().drawer) return;
  bs.set({ drawer: on });
  dropDrawer?.();
  dropDrawer = on ? pushLayer(() => setDrawer(false, true)) : null;
  if (on) requestAnimationFrame(() => focusEl('#bq')); // the drawer shows after this frame's render
  else if (back) focusEl('#full-filters');
}
// Esc, after the engine has gone back a level (it marks a key it used); the search box takes its own Esc first
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !e.defaultPrevented && bs.get().full && !palette.get().open) { e.preventDefault(); setFull(false); }
});
// leaving the Brain tab, or the 3D stage failing, ends it
route.sub(() => { if (route.get().current !== 'brain') setFull(false, false); });
bs.sub(() => { const s = bs.get(); if (s.full && (s.view !== '3d' || s.failed)) setFull(false, false); });

/* ---- the Growth scrubber's months: a bar per month of new pages ---- */
let growthFor: Model | null = null, growthData: { months: string[]; counts: Record<string, number> } | null = null;
export function growthMonths(m: Model): { months: string[]; counts: Record<string, number> } {
  if (growthData && growthFor === m) return growthData;
  const G = GROWTH(), months: string[] = [], counts: Record<string, number> = {};
  // a typo like 0001-01-01 or 9999-12-31 must not make the slider thousands of months long
  const latest = String(+m.day.slice(0, 4) + 1) + m.day.slice(4);
  const born = new Map<string, string>(), days: string[] = G && m.blob ? G.days(m.blob.nodes) : [];
  if (m.blob) m.blob.nodes.ids.forEach((id, i) => born.set(id, days[i]));
  const dates = m.home.pages.map((p) => (G ? G.birth(p, born.get(p.id)) : p.date)).filter((d: unknown): d is string => isDay(d) && d >= '1990' && d <= latest).sort();
  if (dates.length) {
    let y = +dates[0].slice(0, 4), mo = +dates[0].slice(5, 7);
    const end = dates[dates.length - 1].slice(0, 7);
    for (;;) {
      const k = `${y}-${String(mo).padStart(2, '0')}`;
      months.push(k);
      if (k >= end) break;
      if (++mo > 12) { mo = 1; y++; }
    }
  }
  for (const d of dates) counts[d.slice(0, 7)] = (counts[d.slice(0, 7)] || 0) + 1;
  growthFor = m;
  return (growthData = { months, counts });
}
let birthFor: Model | null = null, birthMap: Map<string, string> | null = null;
/** The day the brain counts a page as born (its stamp in the layout, else its date, else when it changed). */
export function birthOf(m: Model, id: string): string {
  const G = GROWTH(), p = m.pages.get(id);
  if (!G || !p || !m.blob) return String(p?.date || p?.updated || '');
  if (birthFor !== m || !birthMap) {
    const days: string[] = G.days(m.blob.nodes);
    birthMap = new Map(m.blob.nodes.ids.map((x, i) => [x, days[i]]));
    birthFor = m;
  }
  return String(G.birth(p, birthMap.get(id)) || '');
}
/** Ask about a page: Home's quick chat gets the question as its text and focus, and nothing is sent. */
export async function askAbout(title: string) {
  show('home');
  await frames(2);
  document.dispatchEvent(new CustomEvent('kf:quick-chat-fill', { detail: t('What do my notes say about {title}?', { title }) }));
}
export { fmtMonth };

/* ---- Save picture: the brain's shape and light as a 1200 x 675 PNG, safe to post anywhere. Its only text is
   the caption, built from two counts and the day, never from a page field. ---- */
const PIC_W = 1200, PIC_H = 675;
// the page's own face (Anek for Devanagari and Malayalam), read once; the old stack when the variable is empty
let pictureFont = '';
const canvasFont = () => (pictureFont ||= `18px ${getComputedStyle(document.documentElement).getPropertyValue('--font-sans').trim() || 'system-ui, "Segoe UI", sans-serif'}`);
function brainPicture(day: string): HTMLCanvasElement | null {
  const p = brain && brain.picture && brain.picture(PIC_W, PIC_H);
  if (!p) return null;
  const g = p.canvas.getContext('2d');
  g.font = canvasFont();
  g.textBaseline = 'alphabetic';
  g.textAlign = 'left';
  g.fillStyle = 'rgba(246, 242, 234, 0.85)';
  g.fillText(t('{pages} in {areas}, kept on this computer', { pages: tn(p.pages, '{n} page', '{n} pages'), areas: tn(p.areas, '{n} area', '{n} areas') }), 24, PIC_H - 24);
  g.textAlign = 'right';
  g.fillStyle = '#ada69a';
  g.fillText(`${fmtDay(day)} ${day.slice(0, 4)}`, PIC_W - 24, PIC_H - 24);
  return p.canvas;
}
function downloadBlob(blob: Blob, name: string) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}
export async function savePicture() {
  const day = (model()?.day || '').slice(0, 10), name = `keepfold-brain-${day}.png`;
  try {
    const c = brainPicture(day);
    const blob = c && await new Promise<Blob | null>((r) => c.toBlob(r, 'image/png'));
    if (!blob) throw new Error(t('That picture could not be made.'));
    if (!LIVE) { downloadBlob(blob, name); toast(t('Picture saved')); return; }
    const url = await new Promise<string>((ok, no) => {
      const fr = new FileReader();
      fr.onload = () => ok(String(fr.result));
      fr.onerror = () => no(new Error(t('That picture could not be made.')));
      fr.readAsDataURL(blob);
    });
    const r = await dapi('/api/brain/picture', { png: url.slice(url.indexOf(',') + 1), day });
    if (r.download) downloadBlob(blob, name);
    if (r.download || r.saved) toast(t('Picture saved'));
  } catch (e) { toast.error((e as Error).message); }
}

export { topPagesOf, kindGroup };
