import { meta, t } from './i18n';
import { splitDayTitle } from './title';

// A page title in the reader's own language: the day titles the importers and day pages write ("Journal 2026-12-22") read as
// "Journal, Tue 22 Dec". Display only: the note keeps its title and its file name.
const noon = (day: string) => new Date(Date.UTC(+day.slice(0, 4), +day.slice(5, 7) - 1, +(day.slice(8, 10) || 1), 12));
const place = () => meta().locale + '-u-nu-latn';

/** "Tue 22 Dec" (the year too when it is not this one); a month "Nov 2026". */
function dayWords(day: string): string {
  const at = noon(day), month = day.length === 7;
  const opts: Intl.DateTimeFormatOptions = month ? { month: 'short', year: 'numeric' }
    : { weekday: 'short', day: 'numeric', month: 'short', ...(at.getUTCFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' as const }) };
  return new Intl.DateTimeFormat(place(), { ...opts, timeZone: 'UTC' }).formatToParts(at).filter((p) => p.type !== 'literal').map((p) => p.value).join(' ');
}

/** The title to draw for a page title: a day title in words, any other title as it is. */
export function shownTitle(title: string): string {
  const d = splitDayTitle(title);
  if (!d) return title;
  const date = dayWords(d.day);
  if (d.kind === 'journal') return t('Journal, {date}', { date });
  if (d.kind === 'calendar') return t('Calendar, {date}', { date });
  return d.priv ? t('Browsing, {date} (private)', { date }) : t('Browsing, {date}', { date });
}
