import { fmt, t, tn } from '../../i18n';
import type { PathRow } from '../store';
import { appTitle } from './model';
import { countsLine, whereYouAre } from './paths';

// The words of a learning path: what a card and the detail say about it, from the server's row. The numbers are paths.ts's; this
// file only words them (through t and tn), so a language switch changes it and node --test never loads it.

type PathTest = NonNullable<PathRow['tests']>[number];
const ENDED = new Set(['done', 'dropped']);

export const isEnded = (p: PathRow) => ENDED.has(p.status);
const at = (iso: string) => iso.slice(0, 10) + 'T12:00';
export const shortDay = (iso: string) => fmt.date(at(iso), { day: 'numeric', month: 'short' });
const dayNumber = (iso: string) => Math.round(Date.parse(iso.slice(0, 10) + 'T00:00Z') / 864e5);

/** "today", "tomorrow", "in 3 days": a distance ahead, lower case, for the middle of a sentence. */
export const inDays = (n: number) => (n <= 0 ? t('today') : n === 1 ? t('tomorrow') : tn(n, 'in {n} day', 'in {n} days'));
/** "today", "yesterday" or the short date, for a day that has gone. */
export const dayWord = (iso: string, today: string) => {
  const gap = dayNumber(today) - dayNumber(iso);
  return gap <= 0 ? t('today') : gap === 1 ? t('yesterday') : shortDay(iso);
};

/** The two paths the server names itself have their words here; a path the person named shows as they wrote it. */
export function pathTitle(p: PathRow): string {
  if (p.kind === 'placement' && p.title === 'Placement prep') return t('Placement prep');
  if (p.kind === 'coursework' && p.title === 'Coursework') return t('Coursework');
  return p.title;
}

/** A company's one stage chip, in words. */
export function stageWord(stage: string): string {
  switch (stage) {
    case 'applied': return t('Applied');
    case 'oa': return 'OA';
    case 'interview': return t('Interview');
    case 'offer': return t('Offer');
    case 'accepted': return t('Accepted');
    case 'joining_letter': return t('Joining letter');
    case 'rejected': return t('Rejected');
    case 'withdrawn': return t('Withdrawn');
    default: return stage;
  }
}

/** The soonest test of the path still ahead and not yet resulted. */
export function nextTest(tests: PathRow['tests']): PathTest | undefined {
  return (tests || []).filter((x) => x.outcome === 'pending' && x.days_left != null && x.days_left >= 0).sort((a, b) => a.days_left! - b.days_left!)[0];
}
export const testName = (x: PathTest) => appTitle(String(x.title || x.company || x.id), x.id);

export const stepsOf = (p: PathRow) => {
  const done = p.phases.reduce((n, x) => n + x.done, 0), left = p.phases.reduce((n, x) => n + x.left, 0);
  return { done, left, total: done + left };
};
export const stepsTicked = (done: number, total: number) => tn(total, '{done} of {n} step ticked', '{done} of {n} steps ticked', { done });

/** The day the path's last phase ended, when it is over. */
const endedDay = (p: PathRow) => p.phases.map((x) => x.ended ?? '').sort().pop() || null;

/** "Finished 14 Nov" for a finished path, else where the person is: the going phase and its section, or "No steps yet". */
export function whereLine(p: PathRow): string | null {
  if (isEnded(p)) {
    const end = endedDay(p), done = p.status === 'done';
    return end ? (done ? t('Finished {day}', { day: shortDay(end) }) : t('Dropped {day}', { day: shortDay(end) })) : done ? t('Finished') : t('Dropped');
  }
  const w = whereYouAre(p);
  if (!w.phase) return p.kind === 'placement' ? t('No sprint yet') : null;
  const total = w.phase.done + w.phase.left;
  const rest = !total ? t('No steps yet') : w.section ?? stepsTicked(w.phase.done, total);
  return p.phases.length > 1 ? `${w.phase.title} · ${rest}` : rest;
}

/** The next dated thing (a test or the deadline), else when the path was last studied. */
export function nextLine(p: PathRow, today: string): string | null {
  const x = nextTest(p.tests);
  if (x && !isEnded(p)) return t('Next: {name} {when}', { name: testName(x), when: inDays(x.days_left!) });
  if (p.days_left != null && p.days_left >= 0 && !isEnded(p)) return t('Deadline {when}', { when: inDays(p.days_left) });
  return p.last_day ? t('Last studied {day}', { day: dayWord(p.last_day, today) }) : t('Not studied yet');
}

/** "4 companies · 12 concepts · 3 due today". */
export function metaLine(p: PathRow): string {
  const total = countsLine(p).total, open = (p.companies || []).filter((c) => !c.closed).length, due = p.due ?? 0;
  return [
    open ? tn(open, '{n} company', '{n} companies') : '',
    total ? tn(total, '{n} concept', '{n} concepts') : t('No concepts yet'),
    due ? t('{n} due today', { n: due }) : '',
  ].filter(Boolean).join(' · ');
}

/** The head's one line of the overview: how many paths and the soonest test across the going ones. */
export function overviewLead(paths: PathRow[]): string {
  if (!paths.length) return t('No learning path yet.');
  const soon = paths.filter((p) => !isEnded(p)).flatMap((p) => nextTest(p.tests) ?? []).sort((a, b) => a.days_left! - b.days_left!)[0];
  const count = tn(paths.length, '{n} path.', '{n} paths.');
  return soon ? `${count} ${t('Next test {when}.', { when: inDays(soon.days_left!) })}` : count;
}

/** The head's one line of a path's page: the going phase (when there are several) and the days to its deadline. */
export function detailLead(p: PathRow): string {
  const bits: string[] = [];
  if (isEnded(p)) bits.push(whereLine(p) ?? '');
  else {
    const w = whereYouAre(p), d = p.days_left;
    if (w.phase && p.phases.length > 1) bits.push(w.phase.title);
    if (d != null && d >= 0) bits.push(d === 0 ? t('Deadline today') : tn(d, '{n} day to its deadline', '{n} days to its deadline'));
  }
  return (bits.filter(Boolean).join('. ') || metaLine(p)) + '.';
}
