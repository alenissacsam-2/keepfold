import { t, tn } from './i18n';
// app.js daysAgo(ts, hours): "today", "yesterday", "N days ago", past a week the local date; with
// `hours`, under a day in hours and every older day as "N days ago".
export function daysAgo(ts: string, hours = false): string {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return '';
  const hr = Math.floor((Date.now() - d.getTime()) / 36e5);
  if (hours && hr < 24) return hr < 1 ? t('less than an hour ago') : tn(hr, '{n} hour ago', '{n} hours ago');
  const n = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  // the local date, as brain3d.js's isoDay: toISOString() alone gives the UTC one
  const day = new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10);
  return n <= 0 ? t('today') : n === 1 ? t('yesterday') : n < 7 || hours ? t('{n} days ago', { n }) : day;
}
