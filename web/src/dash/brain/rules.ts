// The Brain page's rules, as pure functions (no DOM, no i18n: node tests import this file directly). Nothing here is stored:
// every answer is a fold over the home data and the clock.
export const HOUR = 3_600_000;

/** When a page entered the brain, in ms, from its own stamp (the layout's `added`, an ISO time); NaN when it has none or an unreadable one. */
export const keptAt = (added: unknown): number => (typeof added === 'string' ? Date.parse(added) : NaN);

/** True when a page was kept in the last hour. A stamp a minute ahead of the clock (two clocks, a little apart) still counts as now. */
export const keptLastHour = (ts: number, now: number): boolean => !isNaN(ts) && ts - now <= 60_000 && now - ts < HOUR;

/** A concept is due when its next review day is today or earlier. */
export const isDue = (next: unknown, today: string): boolean => typeof next === 'string' && /^\d{4}-\d\d-\d\d/.test(next) && next.slice(0, 10) <= today;

const dayMs = (d: string) => Date.parse(d.slice(0, 10) + 'T00:00:00Z');
export type Ago = { unit: 'now' | 'min' | 'hour' | 'today' | 'yesterday' | 'day' | 'week' | 'month' | 'year'; n: number };
/** How long ago, as a unit and a count (the page words it). `ms` is the exact time when the data has one (under a minute or two reads "now");
 *  else `day` is the page's date and `today` the current day (YYYY-MM-DD), and a same-day page reads "today". */
export function agoOf(ms: number, day: string, now: number, today: string): Ago {
  if (!isNaN(ms) && now - ms < 24 * HOUR) {
    const m = Math.max(0, Math.round((now - ms) / 60_000));
    return m < 2 ? { unit: 'now', n: 0 } : m < 60 ? { unit: 'min', n: m } : { unit: 'hour', n: Math.round(m / 60) };
  }
  const d = Math.round((dayMs(today) - dayMs(day)) / 864e5);
  if (isNaN(d)) return { unit: 'today', n: 0 };
  if (d <= 0) return { unit: 'today', n: 0 };
  if (d === 1) return { unit: 'yesterday', n: 1 };
  if (d < 7) return { unit: 'day', n: d };
  if (d < 30) return { unit: 'week', n: Math.round(d / 7) };
  return d < 365 ? { unit: 'month', n: Math.round(d / 30) } : { unit: 'year', n: Math.round(d / 365) };
}

/** The text the filter looks in, folded: lower case, Latin accents off. Marks of Devanagari and Malayalam stay (they are letters there). */
export const fold = (s: string): string => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
export const wordsOf = (q: string): string[] => fold(q).split(/\s+/).filter(Boolean);

/** Which of `hays` (already folded) hold every word of `q`: a mask, or null when the filter is empty (everything shows). */
export function filterMask(q: string, hays: string[]): Uint8Array | null {
  const ws = wordsOf(q);
  if (!ws.length) return null;
  const out = new Uint8Array(hays.length);
  for (let i = 0; i < hays.length; i++) out[i] = ws.every((w) => hays[i].includes(w)) ? 1 : 0;
  return out;
}

export type Sort = 'kept' | 'title' | 'due' | 'size';
/** `dn`: for a cluster, how many of its concepts are due. */
export type Row = { id: string; kind: string; title: string; cluster: string; kept: string; due: string; n: number; dn?: number };
/** The List's presets (the old Library's, cut to the kinds a brain holds); 'cluster' is the clusters themselves. */
export const PRESETS = ['all', 'cluster', 'concept', 'note', 'project', 'decision', 'chat', 'person'] as const;
export type Preset = (typeof PRESETS)[number];
export const inPreset = (r: { kind: string }, p: Preset): boolean => p === 'all' || r.kind === p;

const collator = new Intl.Collator(); // far quicker than String.localeCompare over a few thousand rows
const byTitle = (a: Row, b: Row) => collator.compare(a.title, b.title);
const later = (a: string, b: string) => (a < b ? 1 : a > b ? -1 : 0);
/** Clusters first (biggest first), then the rest in the chosen order: newest kept first, by title, or soonest due first (those with no due day last).
 *  On the Clusters tab (`clusters`) the clusters themselves take the order: biggest first, by title, most due first or last kept first. */
export function sortRows(rows: Row[], by: Sort, clusters = false): Row[] {
  if (clusters) {
    const c = by === 'title' ? byTitle : by === 'due' ? (a: Row, b: Row) => (b.dn ?? 0) - (a.dn ?? 0) : by === 'kept' ? (a: Row, b: Row) => later(a.kept, b.kept) : (a: Row, b: Row) => b.n - a.n;
    return [...rows].sort((a, b) => c(a, b) || b.n - a.n || byTitle(a, b));
  }
  const cmp = by === 'title' ? byTitle
    : by === 'due' ? (a: Row, b: Row) => -later(a.due || '9999', b.due || '9999') || byTitle(a, b)
      : (a: Row, b: Row) => later(a.kept, b.kept) || byTitle(a, b);
  return [...rows].sort((a, b) => (a.kind === 'cluster' ? 0 : 1) - (b.kind === 'cluster' ? 0 : 1) || (a.kind === 'cluster' && b.kind === 'cluster' ? b.n - a.n || byTitle(a, b) : cmp(a, b)));
}
