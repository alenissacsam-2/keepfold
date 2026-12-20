import { createStore } from '../../store';
import { show } from '../route';
import type { Preset, Sort } from './rules';

// The Brain page's own state: Map or List, the filter, what is picked. The filter is one thing for both views.
export type Sel = { kind: 'cluster' | 'page'; id: string } | null;
export type View = 'map' | 'list';
export const bk = createStore({
  view: 'map' as View,
  q: '', // the filter field's text
  state: null as string | null, // only the concepts in this study state (the Study tiles open the page this way)
  preset: 'all' as Preset, tag: '', cluster: '', sort: 'kept' as Sort, // the List's own: a kind, a #tag, one cluster, an order
  sel: null as Sel,
  fly: { id: '', n: 0 }, // the map flies to this page when n counts up
  live: '', // said once through the page's live region
});
export const setView = (view: View) => { if (bk.get().view !== view) bk.set({ view }); };
export const setFilter = (q: string) => bk.set({ q });
export const clearFilters = () => bk.set({ q: '', state: null, preset: 'all', tag: '', cluster: '' });
export const pick = (sel: Sel) => bk.set({ sel });
export const unpick = () => { if (bk.get().sel) bk.set({ sel: null }); };

/** Show this page on the map and open its card (a Home row, the reader's "Show in brain"). */
export function showPage(id: string) {
  show('brain');
  bk.set({ view: 'map', sel: { kind: 'page', id }, fly: { id, n: bk.get().fly.n + 1 } });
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
