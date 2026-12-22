// The learning paths Study draws, as plain functions over `home.paths` (the server's dashboard.paths rows): no words, no DOM, no
// i18n, so node --test runs this file as is. Older dashboards have no `paths`; every function treats that as an empty list.
import type { Home, PathRow } from '../store';
import { topicsOf, type Topic } from './model.ts';

/* eslint-disable @typescript-eslint/no-explicit-any */
export const STATES = ['solid', 'learning', 'needs_refresh', 'unverified', 'not_started'] as const;
const ENDED = new Set(['done', 'dropped']);

/** The paths, active first, then the latest study day, then title; done and dropped last. Rows without an id are dropped. */
export function pathsOf(h: Home): PathRow[] {
  const rank = (p: PathRow) => (ENDED.has(p.status) ? 1 : 0);
  return ((Array.isArray(h.paths) ? h.paths : []) as PathRow[])
    .filter((p) => p && p.id)
    .slice()
    .sort((a, b) => rank(a) - rank(b) || (b.last_day ?? '').localeCompare(a.last_day ?? '') || String(a.title).localeCompare(String(b.title)));
}

/** The graph nodes of a path's concepts (the server sends ids only), in the path's order; an id the graph lacks is skipped. */
export function pathConcepts(h: Home, p: PathRow): any[] {
  const byId = new Map<string, any>(((h.graph?.nodes || []) as any[]).filter((n) => n.kind === 'concept').map((n) => [n.id, n]));
  return (p.concepts || []).flatMap((id) => byId.get(id) ?? []);
}

export type CountsLine = { parts: { state: (typeof STATES)[number]; n: number }[]; total: number; solidPct: number };
/** The path's concepts by state: the non-empty states in the fixed order, the total and the Solid share (0 to 100). */
export function countsLine(p: PathRow): CountsLine {
  const parts = STATES.map((state) => ({ state, n: +(p.counts?.[state] ?? 0) || 0 })).filter((x) => x.n > 0);
  const total = parts.reduce((n, x) => n + x.n, 0);
  const solid = parts.find((x) => x.state === 'solid')?.n ?? 0;
  return { parts, total, solidPct: total ? Math.round((100 * solid) / total) : 0 };
}

export type Where = {
  phase: PathRow['phases'][number] | null;
  /** 1-based position of the current phase, 0 when none. */
  n: number; of: number;
  section: string | null; step: string | null; last: string | null;
  /** No phase is going: every one is done or dropped, or there are none. */
  finished: boolean;
};
/** Where the person is: the current phase with its position, the heading and step; `finished` when no phase is going. */
export function whereYouAre(p: PathRow): Where {
  const phases = p.phases || [];
  const i = phases.findIndex((x) => x.id === p.current?.phase);
  const phase = i < 0 ? null : phases[i];
  return {
    phase, n: i + 1, of: phases.length, section: phase ? p.current?.section ?? null : null, step: phase ? p.current?.step ?? null : null,
    last: p.last_day ?? null, finished: !phase,
  };
}

type Companies = NonNullable<PathRow['companies']>;
/** The stage a company shows: the server's furthest one, else (an older dashboard) its first application's. */
export const stageOf = (c: Companies[number]): string | null => c.stage ?? c.applications[0]?.stage ?? null;
export type CompanyGroups = Record<'upcoming' | 'waiting' | 'done' | 'idle', Companies>;
const soonest = (c: Companies[number]) => Math.min(...(c.rounds ?? []).filter((r) => r.status === 'upcoming').map((r) => r.days_left ?? Infinity));
/** The one group a company stands in: done when closed, not applied when no stage was reached, upcoming with a round ahead, else waiting for a result (or for news, with no round yet), else done. */
function groupOf(c: Companies[number]): keyof CompanyGroups {
  const rounds = c.rounds ?? [];
  if (c.closed) return 'done';
  if (!stageOf(c)) return 'idle';
  if (rounds.some((r) => r.status === 'upcoming')) return 'upcoming';
  return !rounds.length || rounds.some((r) => r.status === 'waiting') ? 'waiting' : 'done';
}
/** The placement companies in four groups, as sent (upcoming ones by the nearest round first). */
export function companiesOf(p: PathRow): CompanyGroups {
  const out: CompanyGroups = { upcoming: [], waiting: [], done: [], idle: [] };
  for (const c of p.companies || []) out[groupOf(c)].push(c);
  out.upcoming.sort((a, b) => soonest(a) - soonest(b));
  return out;
}

/** The topics (domains) of a path, each with the mean recall of the path's own concepts only (not the whole domain). */
export function topicsOfPath(h: Home, p: PathRow): Topic[] {
  const mine = pathConcepts(h, p);
  if (!mine.length) return [];
  const domains = new Set(mine.map((c) => c.domain));
  const nodes = ((h.graph?.nodes || []) as any[]).filter((n) => n.kind === 'domain' && domains.has(n.id));
  return topicsOf({ ...h, graph: { nodes: [...nodes, ...mine] } }, undefined);
}

export type SheetBars = { done: number; total: number; pct: number; topics: { topic: string; done: number; total: number; pct: number }[] };
const share = (done: number, total: number) => (total ? Math.round((100 * done) / total) : 0);

/** A phase's problem sheet with each share worked out, or null when its steps are not problem links. */
export function sheetBars(phase: PathRow['phases'][number]): SheetBars | null {
  const s = phase.sheet;
  if (!s || !s.total) return null;
  return { done: s.done, total: s.total, pct: share(s.done, s.total), topics: (s.topics ?? []).filter((x) => x.total).map((x) => ({ ...x, pct: share(x.done, x.total) })) };
}

/** Does a path's week carry active minutes? Older dashboards have none, and a week with no timed study draws answers instead. */
export const hasMinutes = (week: { minutes?: number }[] | undefined): boolean => !!week?.some((d) => (d.minutes ?? 0) > 0);
/** The streak a path card shows: two days or more, a single day is not a streak yet. */
export const cardStreak = (p: PathRow): number => ((p.streak ?? 0) >= 2 ? p.streak! : 0);

export type CourseView = {
  id: string; title: string; credits: number | null; grade: string | null;
  /** Share attended, 0 to 100, null before a class was held. `miss`: classes that can still go; `need`: classes in a row to reach 75%. */
  attendance: { pct: number | null; miss: number; need: number } | null;
  marks: { id: string; title: string; text: string }[];
};
const num = (x: unknown) => (typeof x === 'number' && Number.isFinite(x) ? x : null);

/** A coursework path's courses ready to draw: the SGPA to two places (null when none is graded), and per course the grade, attendance and each mark as "score/max". Non-coursework rows give none. */
export function coursesOf(p: PathRow): { sgpa: string | null; courses: CourseView[] } {
  const sgpa = num(p.sgpa);
  const courses = (Array.isArray(p.courses) ? p.courses : []).filter((c) => c && c.id).map((c) => {
    const a = c.attendance, share = a ? num(a.share) : null;
    return {
      id: c.id, title: c.title, credits: num(c.credits), grade: c.grade == null || c.grade === '' ? null : String(c.grade),
      attendance: a ? { pct: share == null ? null : Math.round(100 * share), miss: num(a.can_miss) ?? 0, need: num(a.need) ?? 0 } : null,
      marks: (c.marks || []).filter((m) => num(m.score) != null).map((m) => ({ id: m.id, title: m.title, text: num(m.max) == null ? String(m.score) : `${m.score}/${m.max}` })),
    };
  });
  return { sgpa: sgpa == null ? null : sgpa.toFixed(2), courses };
}
