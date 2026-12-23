import { meta, tn, t } from '../../i18n';
import type { Home } from '../store';
import { examTitle } from './glance';
import { fmtDay, isDay, todayOf } from './model';

/* eslint-disable @typescript-eslint/no-explicit-any */
// What the Due tile says about what comes after today: the nearest test, and when the next review falls due. Plain functions over the home data.

export type NextTest = { id: string; title: string; left: number };

/** The nearest dated test that is not over (today counts); null when no test has a date. */
export function nextTest(h: Home): NextTest | null {
  const tests = ((h.exams || h.assessments || []) as any[]).filter((a) => isDay(a.date) && (a.days_left ?? -1) >= 0);
  const a = tests.sort((x, y) => x.days_left - y.days_left)[0];
  return a ? { id: a.id, title: String(a.title || examTitle(a)), left: a.days_left } : null;
}

/** "today", "in 2 days": how far a test is. */
export const testWhen = (left: number) => (left === 0 ? t('today') : tn(left, 'in {n} day', 'in {n} days'));

const weekday = (day: string) => new Intl.DateTimeFormat(meta().locale, { weekday: 'short', timeZone: 'UTC' }).format(new Date(day + 'T00:00:00Z'));

/** The soonest concept review after today, from each concept's due day in the graph: its title and a day word that reads after "on" (a weekday inside the week, else the date). */
export function nextReview(h: Home): { title: string; when: string } | null {
  const today = todayOf(h);
  const due = ((h.graph?.nodes ?? []) as any[]).filter((n) => n.kind === 'concept' && isDay(n.next_due) && String(n.next_due).slice(0, 10) > today);
  const n = due.sort((a, b) => String(a.next_due).localeCompare(String(b.next_due)))[0];
  if (!n) return null;
  const day = String(n.next_due).slice(0, 10);
  const ahead = (Date.parse(day + 'T00:00:00Z') - Date.parse(today + 'T00:00:00Z')) / 864e5;
  return { title: String(n.title), when: ahead < 7 ? weekday(day) : fmtDay(day) };
}
