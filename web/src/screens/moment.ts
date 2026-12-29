import { dateFormat, fmt, tc, t } from '../i18n';

const midnight = (d: Date) => new Date(d).setHours(0, 0, 0, 0);

/** A local moment in words: "today 2:00 AM", "tomorrow 2:00 AM", "Mon 28 Dec 2:00 AM". `at` is an ISO time without a zone (the app's clock) or epoch seconds. */
export function moment(at: string | number): string {
  const d = new Date(typeof at === 'number' ? at * 1000 : at);
  if (isNaN(d.getTime())) return '';
  const n = Math.round((midnight(d) - midnight(new Date())) / 864e5);
  // Intl writes hi and ml's am/pm in Latin letters: the word comes from the language file instead (English keeps AM and PM)
  const time = dateFormat({ hour: 'numeric', minute: '2-digit' }).formatToParts(d).map((p) => p.type === 'dayPeriod' ? (d.getHours() < 12 ? tc('ampm', 'AM') : tc('ampm', 'PM')) : p.value).join('');
  const day = n === 0 ? t('today') : n === 1 ? t('tomorrow') : n === -1 ? t('yesterday') : fmt.date(d, { weekday: 'short', day: 'numeric', month: 'short' });
  return t('{day} {time}', { day, time });
}
