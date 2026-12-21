// What the Study page draws, as plain functions over the dashboard data: no words, no DOM, no i18n, so node --test runs this
// file as is (erasable TypeScript only). Every number here is a fold of what the server sent; nothing is stored.
import type { Home } from '../store';

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Assessment = Record<string, any>;

/** Concepts taught or asked but not yet checked: the ones to explain back. */
export const explainItems = (h: Home): any[] => ((h.today || []) as any[]).filter((i) => i.kind === 'unchecked' || i.kind === 'asked');

/** Ticks on the readiness gauge (Gauge.tsx). */
export const SEGMENTS = 30;
const pctOf = (x: number) => Math.round(100 * x);

// ---- This week ----

export type Bars = { values: number[]; lit: number | undefined; total: number };
/** Answers per day of this week as bar heights (0 to 100 of the busiest day); today is the lit bar. */
export function weekBars(days: { day: string; answers: number }[] | undefined, today: string): Bars | null {
  if (!days?.length) return null;
  const max = Math.max(1, ...days.map((d) => d.answers));
  const lit = days.findIndex((d) => d.day === today);
  return { values: days.map((d) => Math.round((100 * d.answers) / max)), lit: lit < 0 ? undefined : lit, total: days.reduce((n, d) => n + d.answers, 0) };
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

// ---- Your subjects: the study plans going at once ----

export type Subject = {
  id: string; title: string; step: { n: number; of: number } | null; summary: string | null;
  last: string | null; started: string; due: number;
  /** Modules finished, 0 to 100; null for a plan with no modules (a real-world track). */
  pct: number | null;
};
const SUBJECTS_SHOWN = 12;

/** The server's `subjects` (one row per active plan, the most recent first), as the page draws them. */
export function subjectsOf(h: Home): Subject[] {
  return ((h.subjects || []) as any[]).slice(0, SUBJECTS_SHOWN).map((s) => ({
    id: String(s.id), title: String(s.title ?? s.id), step: s.step ? { n: +s.step.n, of: +s.step.of } : null, summary: s.summary ? String(s.summary) : null,
    last: s.last_day ?? null, started: String(s.started ?? ''), due: +s.due || 0,
    pct: s.step?.of ? Math.round((100 * (s.step.n - 1)) / s.step.of) : null,
  }));
}

/** The first clause of a plan's summary: up to the first stop, comma or dash, cut at 64 characters. */
export function firstClause(summary: string | null): string | null {
  const c = (summary ?? '').split(/[.;:!?,]\s|\s[-–—]\s|\n/)[0].replace(/[.;:!?,]$/, '').trim();
  return c ? (c.length > 64 ? c.slice(0, 63).trimEnd() + '…' : c) : null;
}

/** An application's title for a row: the note's own title, else its id read as words ("accenture-2026" is "Accenture 2026"), never a slug. */
export function appTitle(title: string, id: string): string {
  const raw = String(title || id).trim();
  if (!/^[a-z0-9]+([-_][a-z0-9]+)+$/.test(raw)) return raw;
  return raw.split(/[-_]/).map((w) => (/^\d+$/.test(w) ? w : w[0].toUpperCase() + w.slice(1))).join(' ');
}
