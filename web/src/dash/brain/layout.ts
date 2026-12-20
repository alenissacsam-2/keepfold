// The map's layout, as pure functions over typed arrays (no DOM, no i18n: node tests import this file directly).
// The positions are the brain's own (the layout blob, seen from above); here each topic is pulled together and the topics
// are pushed apart, so the memories read as clusters. Everything the draw loop needs is made once, here, in typed arrays.
import type { Box } from './camera';

export const SLOTS = 9;    // 0 is the grey of an unsorted memory; 1 to 8 are the topics' data colours
export const BUCKETS = 4;  // how bright a memory is, by how recently it changed
export const ALPHAS = [0.45, 0.62, 0.8, 1];
export const SPREAD = 1.5;  // the topics' centres move this much farther from the middle of the map
export const TIGHT = 0.72;  // the memories of one topic keep this much of their distance from its centre
const CELLS = 48;
export const HALO = 1.9; // a topic's halo reaches this many of its radii

export type LayoutIn = {
  ids: string[]; xyz: Float32Array; lobe: Uint16Array; weight: Float32Array;
  lobes: { id: string; title: string; slot?: number; archive?: boolean }[];
  kept: Float64Array; // when each memory was kept, in ms (NaN: unknown)
  due: Uint8Array; // 1: a concept due today
  fade: Float32Array; // 0 to 1: how recently it changed (1 is new)
};
export type Cluster = { id: string; title: string; slot: number; n: number; x: number; y: number; rad: number; lobe: number; box: Box };
export type Grid = { cell: number; x0: number; y0: number; nx: number; ny: number; start: Int32Array; items: Int32Array };
export type Layout = {
  n: number; ids: string[]; x: Float32Array; y: Float32Array; r: Float32Array; cl: Int16Array; slot: Uint8Array;
  order: Uint32Array; starts: Uint32Array; // the memory indices sorted by (slot, bucket); starts has SLOTS * BUCKETS + 1 entries
  kept: Float64Array; keptIdx: Uint32Array; dueIdx: Uint32Array; bigIdx: Uint32Array;
  clusters: Cluster[]; box: Box; grid: Grid;
};

const EMPTY: Layout = {
  n: 0, ids: [], x: new Float32Array(0), y: new Float32Array(0), r: new Float32Array(0), cl: new Int16Array(0), slot: new Uint8Array(0),
  order: new Uint32Array(0), starts: new Uint32Array(SLOTS * BUCKETS + 1), kept: new Float64Array(0), keptIdx: new Uint32Array(0), dueIdx: new Uint32Array(0), bigIdx: new Uint32Array(0),
  clusters: [], box: [0, 0, 1, 1], grid: { cell: 1, x0: 0, y0: 0, nx: 1, ny: 1, start: new Int32Array(2), items: new Int32Array(0) },
};

export function layoutOf(inp: LayoutIn): Layout {
  const n = inp.ids.length;
  if (!n) return EMPTY;
  const x = new Float32Array(n), y = new Float32Array(n), r = new Float32Array(n), slot = new Uint8Array(n), cl = new Int16Array(n).fill(-1);
  const L = inp.lobes.length, sx = new Float64Array(L), sy = new Float64Array(L), cnt = new Uint32Array(L);
  for (let i = 0; i < n; i++) {
    x[i] = inp.xyz[i * 3]; y[i] = -inp.xyz[i * 3 + 2]; // the brain's front (+z) at the top
    const k = inp.lobe[i];
    if (k < L) { sx[k] += x[i]; sy[k] += y[i]; cnt[k]++; }
  }
  // the topics that show: those with a memory, the unsorted archive left out of the names
  const lobeOf = new Int16Array(L).fill(-1), clusters: Cluster[] = [];
  let mx = 0, my = 0, mn = 0;
  for (let k = 0; k < L; k++) if (cnt[k]) { mx += sx[k]; my += sy[k]; mn += cnt[k]; }
  mx /= mn || 1; my /= mn || 1;
  for (let k = 0; k < L; k++) {
    const l = inp.lobes[k];
    if (!cnt[k]) continue;
    const cx = sx[k] / cnt[k], cy = sy[k] / cnt[k];
    if (!l.archive) { lobeOf[k] = clusters.length; clusters.push({ id: l.id, title: l.title, slot: l.slot && l.slot >= 1 && l.slot < SLOTS ? l.slot : 0, n: cnt[k], x: mx + (cx - mx) * SPREAD, y: my + (cy - my) * SPREAD, rad: 0, lobe: k, box: [Infinity, Infinity, -Infinity, -Infinity] }); }
    sx[k] = cx; sy[k] = cy; // from here the topic's centre (before the spread)
  }
  const ss = new Float64Array(clusters.length);
  for (let i = 0; i < n; i++) {
    const k = inp.lobe[i];
    if (k >= L) continue;
    const c = lobeOf[k];
    const cx = sx[k], cy = sy[k];
    if (c >= 0) { // the memory keeps TIGHT of its distance from the centre, around the centre's new place
      const d2 = (x[i] - cx) ** 2 + (y[i] - cy) ** 2;
      ss[c] += d2 * TIGHT * TIGHT;
      x[i] = clusters[c].x + (x[i] - cx) * TIGHT; y[i] = clusters[c].y + (y[i] - cy) * TIGHT;
      cl[i] = c;
      const bx = clusters[c].box;
      bx[0] = Math.min(bx[0], x[i]); bx[1] = Math.min(bx[1], y[i]); bx[2] = Math.max(bx[2], x[i]); bx[3] = Math.max(bx[3], y[i]);
      slot[i] = clusters[c].slot;
    } else { slot[i] = 0; x[i] = mx + (x[i] - mx) * SPREAD; y[i] = my + (y[i] - my) * SPREAD; }
  }
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (let i = 0; i < n; i++) { if (x[i] < x0) x0 = x[i]; if (x[i] > x1) x1 = x[i]; if (y[i] < y0) y0 = y[i]; if (y[i] > y1) y1 = y[i]; }
  const span = Math.max(x1 - x0, y1 - y0, 1e-6); // the grid's box: every memory
  clusters.forEach((c, i) => { c.rad = Math.max(1.8 * Math.sqrt(ss[i] / c.n / 2), span * 0.02); });
  // the box the camera fits is the topics' halos, not the stragglers at the tails: a few far memories must not shrink the whole map
  let f0 = Infinity, g0 = Infinity, f1 = -Infinity, g1 = -Infinity;
  for (const c of clusters) { f0 = Math.min(f0, c.x - c.rad * HALO); f1 = Math.max(f1, c.x + c.rad * HALO); g0 = Math.min(g0, c.y - c.rad * HALO); g1 = Math.max(g1, c.y + c.rad * HALO); }
  const fitBox: Box = clusters.length ? [f0, g0, f1, g1] : [x0, y0, x1, y1];

  // sizes, brightness buckets, and the draw order: counting sort by (slot, bucket)
  const bucket = new Uint8Array(n), starts = new Uint32Array(SLOTS * BUCKETS + 1);
  const big: number[] = [], due: number[] = [], keptList: number[] = [];
  for (let i = 0; i < n; i++) {
    const w = Math.min(1, Math.max(0, inp.weight[i]));
    r[i] = 0.7 + 2.6 * Math.sqrt(w);
    bucket[i] = Math.min(BUCKETS - 1, Math.floor(Math.min(1, Math.max(0, inp.fade[i])) * BUCKETS));
    starts[slot[i] * BUCKETS + bucket[i] + 1]++;
    if (r[i] > 2.2) big.push(i);
    if (inp.due[i]) due.push(i);
    if (!isNaN(inp.kept[i])) keptList.push(i);
  }
  for (let k = 0; k < SLOTS * BUCKETS; k++) starts[k + 1] += starts[k];
  const order = new Uint32Array(n), at = starts.slice(0, SLOTS * BUCKETS);
  for (let i = 0; i < n; i++) order[at[slot[i] * BUCKETS + bucket[i]]++] = i;

  // the hit grid, in world space (counting sort again: one array of cell starts, one of members)
  const cell = span / CELLS, nx = Math.ceil((x1 - x0) / cell) + 1, ny = Math.ceil((y1 - y0) / cell) + 1, gs = new Int32Array(nx * ny + 1), cellOf = new Int32Array(n);
  for (let i = 0; i < n; i++) { cellOf[i] = Math.floor((y[i] - y0) / cell) * nx + Math.floor((x[i] - x0) / cell); gs[cellOf[i] + 1]++; }
  for (let k = 0; k < nx * ny; k++) gs[k + 1] += gs[k];
  const items = new Int32Array(n), gat = gs.slice(0, nx * ny);
  for (let i = 0; i < n; i++) items[gat[cellOf[i]]++] = i;

  return {
    n, ids: inp.ids, x, y, r, cl, slot, order, starts, kept: inp.kept, keptIdx: Uint32Array.from(keptList), dueIdx: Uint32Array.from(due), bigIdx: Uint32Array.from(big),
    clusters, box: fitBox, grid: { cell, x0, y0, nx, ny, start: gs, items },
  };
}

/** The memory nearest the world point (wx, wy) within `reach` world units, skipping memories `skip` refuses; -1 when none. No allocation. */
export function nearest(L: Layout, wx: number, wy: number, reach: number, skip?: (i: number) => boolean): number {
  const g = L.grid, cx = Math.floor((wx - g.x0) / g.cell), cy = Math.floor((wy - g.y0) / g.cell), c = Math.ceil(reach / g.cell);
  let best = -1, bd = reach * reach;
  for (let b = Math.max(0, cy - c); b <= Math.min(g.ny - 1, cy + c); b++) {
    for (let a = Math.max(0, cx - c); a <= Math.min(g.nx - 1, cx + c); a++) {
      const cellAt = b * g.nx + a;
      for (let j = g.start[cellAt]; j < g.start[cellAt + 1]; j++) {
        const i = g.items[j];
        if (skip && skip(i)) continue;
        const d = (L.x[i] - wx) ** 2 + (L.y[i] - wy) ** 2;
        if (d < bd) { bd = d; best = i; }
      }
    }
  }
  return best;
}

/** The topic whose halo holds the world point, nearest centre first; -1 when none. */
export function clusterAt(L: Layout, wx: number, wy: number): number {
  let best = -1, bd = Infinity;
  L.clusters.forEach((c, i) => { const d = Math.hypot(c.x - wx, c.y - wy); if (d < c.rad * HALO && d < bd) { bd = d; best = i; } });
  return best;
}
