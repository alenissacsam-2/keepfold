// What the Study page draws, as plain functions over the dashboard data: no words, no DOM, no i18n, so node --test runs this
// file as is (erasable TypeScript only). Every number here is a fold of what the server sent; nothing is stored.
import type { Home } from '../store';

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Assessment = Record<string, any>;

/** Concepts taught or asked but not yet checked: the ones to explain back. */
export const explainItems = (h: Home): any[] => ((h.today || []) as any[]).filter((i) => i.kind === 'unchecked' || i.kind === 'asked');

/** The learner model checked against what happened (dashboard history.honesty): the test forecasts against the results, and how
 *  often the solution was given against how often the learner was right alone. A part with nothing to say is left out. */
export type Honesty = { forecast?: { pct: number; passed: number; n: number }; offload?: { given: number; total: number; pct: number } };
export function honestyOf(h: Home): Honesty {
  const x = h.history?.honesty, f = x?.forecast, o = x?.offload, out: Honesty = {};
  if (f?.n) out.forecast = { pct: pctOf(f.mean), passed: f.passed, n: f.n };
  if (o?.given && o.own) out.offload = { given: o.given, total: o.total, pct: pctOf(o.own_right / o.own) };
  return out;
}

/** Ticks on the readiness gauge (Gauge.tsx). */
export const SEGMENTS = 30;
const pctOf = (x: number) => Math.round(100 * x);

// ---- This week ----

export type Bars = { values: number[]; lit: number | undefined; total: number };
/** Answers (or active minutes) per day of this week as bar heights (0 to 100 of the busiest day); today is the lit bar. */
export function weekBars(days: { day: string; answers: number; minutes?: number }[] | undefined, today: string, by: 'answers' | 'minutes' = 'answers'): Bars | null {
  if (!days?.length) return null;
  const n = (d: { answers: number; minutes?: number }) => (by === 'minutes' ? d.minutes ?? 0 : d.answers);
  const max = Math.max(1, ...days.map(n));
  const lit = days.findIndex((d) => d.day === today);
  return { values: days.map((d) => Math.round((100 * n(d)) / max)), lit: lit < 0 ? undefined : lit, total: days.reduce((sum, d) => sum + n(d), 0) };
}

// ---- Topics ----

export type Topic = { id: string; title: string; pct: number; due: string | null; hot: boolean };
const TOPICS_SHOWN = 6;
/** The topics (domains) a test covers, or all of them without a test: each with the mean recall of its concepts (a concept never
 *  reviewed counts 0). The weakest is `hot`. Shown strongest first; with more than six, the six weakest. */
export function topicsOf(h: Home, a: Assessment | undefined): Topic[] {
  const nodes = ((h.graph?.nodes || []) as any[]);
  const named = new Set<string>((a?.domains || []) as string[]);
  const concepts = nodes.filter((n) => n.kind === 'concept' && n.domain);
  const rows: Topic[] = nodes
    .filter((n) => n.kind === 'domain' && (!named.size || named.has(n.title)))
    .map((d) => {
      const mine = concepts.filter((c) => c.domain === d.id);
      const due = mine.map((c) => c.next_due as string | null).filter((x): x is string => !!x).sort()[0] ?? null;
      return { id: d.id as string, title: d.title as string, pct: mine.length ? pctOf(mine.reduce((n, c) => n + (c.r ?? 0), 0) / mine.length) : 0, due, hot: false, n: mine.length };
    })
    .filter((r) => r.n > 0)
    .sort((x, y) => x.pct - y.pct || x.title.localeCompare(y.title))
    .slice(0, TOPICS_SHOWN)
    .map(({ n: _n, ...r }) => r);
  if (rows.length > 1) rows[0].hot = true;
  return rows.reverse();
}

/** Open mistakes, most recent first as the server sorts them, five at most. */
export const openMistakes = (h: Home): any[] => ((h.mistakes || []) as any[]).filter((m) => m.status === 'open').slice(0, 5);

/** An application's title for a row: the note's own title, else its id read as words ("accenture-2026" is "Accenture 2026"), never a slug. */
export function appTitle(title: string, id: string): string {
  const raw = String(title || id).trim();
  if (!/^[a-z0-9]+([-_][a-z0-9]+)+$/.test(raw)) return raw;
  return raw.split(/[-_]/).map((w) => (/^\d+$/.test(w) ? w : w[0].toUpperCase() + w.slice(1))).join(' ');
}
