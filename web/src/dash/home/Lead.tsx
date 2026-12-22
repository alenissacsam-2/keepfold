import { useEffect, useState } from 'react';
import { t, tn, tr } from '../../i18n';
import { useStore } from '../../store';
import { needs } from '../needs';
import { dash } from '../store';
import { dueMinutes, dueWeek, weekGrowth } from './glance';
import { edition, feedItems, isDay, todayOf } from './model';

// One more quiet line, on the first open of a day only: how long until the nearest test (the day it last showed is kept in this browser).
const TEST_DAY = 'keepfold.home.test-line';
const localDay = () => new Date().toLocaleDateString('en-CA');
function useFirstOpenToday() {
  const [first] = useState(() => { try { return localStorage.getItem(TEST_DAY) !== localDay(); } catch { return false; } });
  useEffect(() => { try { localStorage.setItem(TEST_DAY, localDay()); } catch { /* storage off: the line stays off */ } }, []);
  return first;
}
const testLine = (home: object): string | null => {
  const h = home as { exams?: unknown; assessments?: unknown };
  const left = ((h.exams || h.assessments || []) as { date?: unknown; days_left?: number }[]).filter((a) => isDay(a.date) && (a.days_left ?? -1) >= 0).map((a) => a.days_left!);
  if (!left.length) return null;
  const n = Math.min(...left);
  return n === 0 ? t('Your test is today.') : tn(n, 'Your test is in {n} day.', 'Your test is in {n} days.');
};

// The line under the greeting: the real counts, in bold. The student's says what is due and what waits for a click; the memory
// edition's says what was kept this week, how often AI apps asked, and what waits. A count that is zero is left out.
export default function Lead() {
  const home = useStore(dash).home;
  const lines = useStore(needs).n, firstOpen = useFirstOpenToday();
  if (!home) return null;
  const { studies, personal } = edition(home);
  const b = (s: string) => <b>{s}</b>;
  const byId = new Map(home.pages.map((p) => [p.id, p]));
  const waiting = lines > 0 ? b(tn(lines, '{n} line', '{n} lines')) : null; // the memory edition's wording
  if (studies) {
    const d = dueWeek(home, byId), due = d.count;
    const reviews = due > 0 ? b(tn(due, '{n} review', '{n} reviews')) : null;
    const first = reviews ? tr('{reviews} due today.', { reviews }) : t('Nothing is due today.');
    const approve = lines > 0 ? ' ' + tn(lines, '{n} item needs your approval.', '{n} items need your approval.') : '';
    const test = firstOpen ? testLine(home) : null;
    return <>{first}{due > 0 && ' ' + t('About {min} in all.', { min: tn(dueMinutes(d, lines), '{n} minute', '{n} minutes') })}{approve}{test && ' ' + test}</>;
  }
  const week = new Set<string>(), today = todayOf(home), from = isDay(today) ? Date.parse(today + 'T00:00:00Z') - 6 * 864e5 : 0;
  for (const i of [...feedItems(home, 'today', personal), ...feedItems(home, 'week', personal)]) if (isDay(i.day) && Date.parse(String(i.day).slice(0, 10) + 'T00:00:00Z') >= from) week.add([i.ts, i.kind, i.id].join('|'));
  // the live feed counts what was kept; a snapshot has no feed, so the pages the brain took in this week stand for it
  const kept = week.size || weekGrowth(home, byId)?.n || 0;
  return (
    <>
      {kept > 0 ? tr('You kept {n} this week.', { n: b(tn(kept, '{n} thing', '{n} things')) }) : t('Nothing kept this week yet.')}
      {waiting && <> {tr('{lines} wait for your click.', { lines: waiting })}</>}
    </>
  );
}
