// What the Brain's rails list, from the home's `rails` (dashboard/rails.py, capped there) with the topics hidden for a shared screen taken out.
// Pure: no DOM, no i18n, so the node tests import it as it is.
export type RailsData = {
  week: { c: string; n: number }[];
  orphans: { n: number; rows: { id: string; to?: string }[] };
  gaps: { n: number; rows: { a: string; b: string; tag: string }[] };
  due: { n: number; rows: { id: string }[] };
  stubs: { n: number; rows: { id: string; n: number; by: string[] }[] };
};
export const RAILS = ['week', 'orphans', 'gaps', 'due', 'wanted'] as const;
export type Rail = (typeof RAILS)[number];

/** True when `r` has the five lists (an older snapshot has none, and the rails then do not show). */
export const hasRails = (r: unknown): r is RailsData => {
  const x = r as Partial<RailsData> | null | undefined;
  return !!x && Array.isArray(x.week) && !!x.orphans && !!x.gaps && !!x.due && !!x.stubs;
};

/** The lists without what a hidden topic owns. `clusterOf(pageId)` is a page's topic id, or undefined for a page the dashboard does not show (that row is dropped).
 *  A suggested link into a hidden topic is dropped, and so is a missing page that a page of a hidden topic cites (it would say what that page is about). Counts fall by the rows taken out. */
export function visibleRails(r: RailsData, clusterOf: (id: string) => string | undefined, hide: readonly string[]): RailsData {
  const off = new Set(hide), shown = (id: string) => { const c = clusterOf(id); return c !== undefined && !off.has(c); };
  const keep = <T,>(rows: T[], ok: (row: T) => boolean) => { const kept = rows.filter(ok); return { kept, n: -(rows.length - kept.length) }; };
  const orphans = keep(r.orphans.rows, (x) => shown(x.id)), due = keep(r.due.rows, (x) => shown(x.id));
  const gaps = keep(r.gaps.rows, (x) => !off.has(x.a) && !off.has(x.b)), stubs = keep(r.stubs.rows, (x) => x.by.every(shown));
  return {
    week: r.week.filter((x) => !off.has(x.c)),
    orphans: { n: r.orphans.n + orphans.n, rows: orphans.kept.map((x) => (x.to !== undefined && !shown(x.to) ? { id: x.id } : x)) },
    gaps: { n: r.gaps.n + gaps.n, rows: gaps.kept },
    due: { n: r.due.n + due.n, rows: due.kept },
    stubs: { n: r.stubs.n + stubs.n, rows: stubs.kept },
  };
}

/** How many each rail has, for its chip (This week counts the topics listed). */
export const countOf = (r: RailsData, rail: Rail): number => rail === 'week' ? r.week.length : rail === 'wanted' ? r.stubs.n : r[rail].n;

/** The rail to open first: the first with something in it, else This week. */
export const firstRail = (r: RailsData): Rail => RAILS.find((x) => countOf(r, x) > 0) ?? 'week';

/** A missing page's id as the words it is written with ("binary-search" is "binary search"). */
export const slugWords = (id: string): string => id.replace(/[-_]+/g, ' ').trim();
