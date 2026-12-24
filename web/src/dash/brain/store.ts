import { createStore } from '../../store';
import { show } from '../route';
import type { Preset, Sort } from './rules';

// The Brain page's own state: the 3D brain, the galaxy or the List (the map stands in for both where there is no 3D), the filter, what is picked.
// The filter is one thing for every view.
export type Sel = { kind: 'cluster' | 'page'; id: string } | { kind: 'site'; id: string; title: string; words: string[] } | null;
export type Layer = 'due' | 'recent' | 'sites' | null;
export type View = 'brain' | 'galaxy' | 'map' | 'list';
export type Look = 'low' | 'balanced' | 'high';
export type Slab = { axis: 0 | 1 | 2; pos: number } | null; // axis: 0 side to side, 1 top to bottom, 2 front to back; pos 0 to 1
export const LOOKS: Look[] = ['low', 'balanced', 'high'];
// Look quality is kept in the old Look panel's key, which holds only the style keys that differ from the default (the default tier, balanced, is no entry).
const LOOK_KEY = 'keepfold.brain.style';
function savedLook(): Look {
  try { const q = JSON.parse(localStorage.getItem(LOOK_KEY) || 'null')?.quality; if (LOOKS.includes(q)) return q; } catch { /* storage blocked or bad JSON: the default */ }
  return 'balanced';
}
function keepLook(look: Look) {
  try {
    const o = JSON.parse(localStorage.getItem(LOOK_KEY) || 'null') ?? {};
    if (look === 'balanced') delete o.quality; else o.quality = look;
    if (Object.keys(o).length) localStorage.setItem(LOOK_KEY, JSON.stringify(o)); else localStorage.removeItem(LOOK_KEY);
  } catch { /* not kept */ }
}
export const bk = createStore({
  view: 'brain' as View,
  can3d: false, // Brain.tsx says whether this computer can draw the 3D views (WebGL2, motion allowed, a layout, the engine)
  full: false, // the 3D stage fills the window (E; Esc leaves)
  lens: false, // the Memory lens (R): each concept glows by how well it is remembered today
  look: savedLook(), // the engine's render quality
  hide: [] as string[], // topics kept off the 3D stages, the key's list and the rails (a shared screen); never kept past this page load
  slab: null as Slab, // the 3D slicing slab: where along which axis the pages are bright
  q: '', // the filter field's text
  layer: null as Layer, // the key's chips: only what is due, only what was kept in the last hour, or only the websites (the rest dims)
  state: null as string | null, // only the concepts in this study state (the Study tiles open the page this way)
  preset: 'all' as Preset, tag: '', cluster: '', sort: 'kept' as Sort, // the List's own: a kind, a #tag, one cluster, an order
  sel: null as Sel,
  fly: { id: '', n: 0 }, // the map flies to this page when n counts up
  live: '', // said once through the page's live region
});
/** The view that shows: a 3D view where there is no 3D is the map. */
export const viewOf = (s: { view: View; can3d: boolean }): View => (s.view === 'brain' || s.view === 'galaxy') && !s.can3d ? 'map' : s.view;
/** What the view switch offers, in order. */
export const choicesOf = (can3d: boolean): View[] => (can3d ? ['brain', 'galaxy', 'list'] : ['map', 'list']);
export const setView = (view: View) => {
  const { layer } = bk.get();
  if (bk.get().view !== view) bk.set({ view, layer: layer === 'sites' && (view === 'list' || view === 'map') ? null : layer }); // websites live on the 3D stages only
};
export const toggleLayer = (l: Exclude<Layer, null>) => bk.set({ layer: bk.get().layer === l ? null : l });
/** V: the next view in the switch. */
export function cycleView() {
  const s = bk.get(), list = choicesOf(s.can3d), at = list.indexOf(viewOf(s));
  setView(list[(at + 1) % list.length]);
}
/** The 3D views (the brain, the galaxy): where the full view, the lens and the look quality apply. */
export const is3d = (s: { view: View; can3d: boolean }) => { const v = viewOf(s); return v === 'brain' || v === 'galaxy'; };
export const toggleFull = () => { const s = bk.get(); if (s.full || is3d(s)) bk.set({ full: !s.full }); };
export const leaveFull = () => { if (bk.get().full) bk.set({ full: false }); };
export const toggleLens = () => { const s = bk.get(); if (is3d(s)) bk.set({ lens: !s.lens }); };
export const setLook = (look: Look) => { keepLook(look); bk.set({ look }); };
export const toggleHidden = (cluster: string) => { const h = bk.get().hide; bk.set({ hide: h.includes(cluster) ? h.filter((c) => c !== cluster) : [...h, cluster] }); };
export const setSlab = (slab: Slab) => bk.set({ slab });
export const setFilter = (q: string) => bk.set({ q });
export const clearFilters = () => bk.set({ q: '', layer: null, state: null, preset: 'all', tag: '', cluster: '' });
export const pick = (sel: Sel) => bk.set({ sel });
export const unpick = () => { if (bk.get().sel) bk.set({ sel: null }); };

/** Show this page in the brain (the map where there is no 3D) and open its card (a Home row, the reader's "Show in brain"). */
export function showPage(id: string) {
  show('brain');
  bk.set({ view: 'brain', sel: { kind: 'page', id }, fly: { id, n: bk.get().fly.n + 1 } });
}
/** The reader's #tag chips: the List, only the memories with that tag. */
export function setTag(tag: string) {
  show('brain');
  bk.set({ view: 'list', tag, q: '', preset: 'all', cluster: '', state: null });
}
/** A cluster card's Open: the List, only that cluster's memories. */
export function openCluster(id: string) { bk.set({ view: 'list', cluster: id, preset: 'all', tag: '' }); }

// The page answers two events, so a place that does not import this store can send the person here: `kf:brain-show` (a page id: fly to
// it and open its card) and `kf:brain-state` (a study state: the List with only that state's memories).
document.addEventListener('kf:brain-show', (e) => showPage(String((e as CustomEvent).detail)));
document.addEventListener('kf:brain-state', (e) => {
  show('brain');
  bk.set({ view: 'list', state: String((e as CustomEvent).detail), q: '', preset: 'concept', tag: '', cluster: '', sel: null });
});
