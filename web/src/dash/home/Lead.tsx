import { t, tn, tr } from '../../i18n';
import { useStore } from '../../store';
import { needs } from '../needs';
import { dash } from '../store';
import { dueWeek, minutesFor, weekGrowth } from './glance';
import { edition, feedItems, isDay, todayOf } from './model';

// The line under the greeting: the real counts, in bold. The student's says what is due and what waits for a click; the memory
// edition's says what was kept this week, how often AI apps asked, and what waits. A count that is zero is left out.
export default function Lead() {
  const home = useStore(dash).home;
  const lines = useStore(needs).n;
  if (!home) return null;
  const { studies, personal } = edition(home);
  const b = (s: string) => <b>{s}</b>;
  const byId = new Map(home.pages.map((p) => [p.id, p]));
  const waiting = lines > 0 ? b(tn(lines, '{n} line', '{n} lines')) : null;
  if (studies) {
    const due = dueWeek(home, byId).count;
    const reviews = due > 0 ? b(tn(due, '{n} review', '{n} reviews')) : null;
    const first = reviews && waiting ? tr('{reviews} due and {lines} wait for your click.', { reviews, lines: waiting })
      : reviews ? tr('{reviews} due today.', { reviews }) : waiting ? tr('{lines} wait for your click.', { lines: waiting }) : t('Nothing is due today.');
    return <>{first}{due > 0 && ' ' + t('About {min} in all.', { min: tn(minutesFor(due, lines), '{n} minute', '{n} minutes') })}</>;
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
