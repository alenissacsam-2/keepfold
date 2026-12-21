import { createStore } from '../../store';
import { show } from '../route';
import type { Preset, Sort } from './rules';

// The Brain page's own state: the 3D brain, the galaxy or the List (the map stands in for both where there is no 3D), the filter, what is picked.
// The filter is one thing for every view.
export type Sel = { kind: 'cluster' | 'page'; id: string } | { kind: 'site'; id: string; title: string; words: string[] } | null;
export type Layer = 'due' | 'recent' | 'sites' | null;
export type View = 'brain' | 'galaxy' | 'map' | 'list';
export const bk = createStore({
  view: 'brain' as View,
  can3d: false, // Brain.tsx says whether this computer can draw the 3D views (WebGL2, motion allowed, a layout, the engine)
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
