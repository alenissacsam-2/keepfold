import { kindWord } from '../search';
import type { Home, Page } from '../store';
import { decode, kindGroup, modelOf, type Model } from './model';
import { layoutOf, type Layout } from './layout';
import { fold, isDue, keptAt, type Row } from './rules';

// What the Brain page draws, made once per home data (the data is replaced, never changed, so the model is the cache key):
// the layout for the canvas, the text each memory is found by, the links between clusters and the numbers a cluster's card shows.
export type Link = { c: number; w: number };
export type BrainData = {
  m: Model; L: Layout; hay: string[]; at: Map<string, number>; clusterAt: Map<string, number>;
  links: Link[][]; due: Int32Array; dueAt: Uint8Array; pages: (Page | undefined)[];
};
const cache = new WeakMap<Model, BrainData>();

export function brainData(m: Model): BrainData {
  let d = cache.get(m);
  if (d) return d;
  const b = m.blob, ids: string[] = [], keep: number[] = [];
  if (b) b.nodes.ids.forEach((id, i) => { if (m.pages.has(id)) { ids.push(id); keep.push(i); } }); // a website of the stem is not a memory
  const n = ids.length, xyz = new Float32Array(n * 3), lobe = new Uint16Array(n), weight = new Float32Array(n), kept = new Float64Array(n), due = new Uint8Array(n), fade = new Float32Array(n);
  if (b) {
    const X = decode(b.nodes.xyz, 'f32') as Float32Array, Lb = decode(b.nodes.lobe, 'u16') as Uint16Array, W = decode(b.nodes.weight, 'f32') as Float32Array;
    const latest = m.home.pages.reduce((a, p) => { const x = String(p.updated || ''); return x > a ? x : a; }, '');
    const t1 = Date.parse(latest || m.day) || Date.now();
    keep.forEach((src, i) => {
      const p = m.pages.get(ids[i])!;
      xyz.set(X.subarray(src * 3, src * 3 + 3), i * 3);
      lobe[i] = Lb[src]; weight[i] = W[src];
      kept[i] = keptAt(b.nodes.added?.[ids[i]]);
      due[i] = p.kind === 'concept' && isDue(m.gn.get(p.id)?.next_due, m.day) ? 1 : 0;
      const age = Math.max(0, (t1 - (Date.parse(String(p.updated || p.date || '')) || t1)) / 864e5);
      fade[i] = Math.exp(-age / 120);
    });
  }
  const L = layoutOf({ ids, xyz, lobe, weight, lobes: b?.lobes ?? [], kept, due, fade });
  const at = new Map(ids.map((id, i) => [id, i])), clusterAt = new Map(L.clusters.map((c, i) => [c.id, i]));
  const pages = ids.map((id) => m.pages.get(id));
  const hay = ids.map((id, i) => {
    const p = pages[i]!, c = L.cl[i] >= 0 ? L.clusters[L.cl[i]].title : '';
    return fold(`${p.title} ${c} ${kindWord(p.kind)} ${((p.tags ?? []) as string[]).join(' ')}`);
  });
  // how strongly two clusters are tied: the links between their pages
  const tie = L.clusters.map(() => new Map<number, number>());
  for (const p of m.home.pages) {
    const a = clusterAt.get(p.cluster ?? '');
    if (a === undefined) continue;
    for (const l of (p.links ?? []) as string[]) {
      const bc = clusterAt.get(m.pages.get(l)?.cluster ?? '');
      if (bc === undefined || bc === a) continue;
      tie[a].set(bc, (tie[a].get(bc) ?? 0) + 1);
      tie[bc].set(a, (tie[bc].get(a) ?? 0) + 1);
    }
  }
  const links = tie.map((t) => [...t].map(([c, w]) => ({ c, w })).sort((x, y) => y.w - x.w || x.c - y.c).slice(0, 5));
  const dueBy = new Int32Array(L.clusters.length);
  for (let i = 0; i < n; i++) if (due[i] && L.cl[i] >= 0) dueBy[L.cl[i]]++;
  d = { m, L, hay, at, clusterAt, links, due: dueBy, dueAt: due, pages };
  cache.set(m, d);
  return d;
}
export const dataOf = (home: Home): BrainData => brainData(modelOf(home));

/** The List's rows: every cluster, then every memory, with the day it was kept (the layout's stamp, else the page's date) and its next review day. */
export function rowsOf(d: BrainData): Row[] {
  const { m, L } = d, rows: Row[] = L.clusters.map((c, k) => ({ id: c.id, kind: 'cluster', title: c.title, cluster: c.id, kept: '', due: '', n: c.n, dn: d.due[k] }));
  d.pages.forEach((p, i) => {
    if (!p) return;
    const kept = isNaN(L.kept[i]) ? String(p.updated || p.date || '') : new Date(L.kept[i]).toISOString(), k = L.cl[i];
    rows.push({ id: p.id, kind: kindGroup(p), title: String(p.title), cluster: k >= 0 ? L.clusters[k].id : '', kept, due: p.kind === 'concept' ? String(m.gn.get(p.id)?.next_due ?? '') : '', n: 1 });
    if (k >= 0 && kept > rows[k].kept) rows[k].kept = kept; // a cluster was last kept when its newest memory was
  });
  return rows;
}
