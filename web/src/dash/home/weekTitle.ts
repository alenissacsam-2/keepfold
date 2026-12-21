// A weekly digest's title, split (plain function: no words, no DOM, so node --test runs it as is).
const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
const WEEK_TITLE = /^Week (\d{1,2})(?: of \d{4})?\s*\(\s*(\d{1,2}) ([A-Za-z]{3})(?: (\d{4}))? to (\d{1,2}) ([A-Za-z]{3}) (\d{4})\s*\)$/;
const iso = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, d)).toISOString().slice(0, 10);
/** A title the weekly digest writes, split into the week number, its first and last day, and whether `today` falls inside it; null for any other title. */
export function splitWeekTitle(title: string, today: string): { n: number; start: string; end: string; current: boolean } | null {
  const m = WEEK_TITLE.exec(title.trim());
  if (!m) return null;
  const a = MONTHS.indexOf(m[3].toLowerCase()), b = MONTHS.indexOf(m[6].toLowerCase());
  if (a < 0 || b < 0) return null;
  const start = iso(m[4] ? +m[4] : +m[7] - (a > b ? 1 : 0), a, +m[2]), end = iso(+m[7], b, +m[5]);
  return { n: +m[1], start, end, current: /^\d{4}-\d{2}-\d{2}/.test(today) && today.slice(0, 10) >= start && today.slice(0, 10) <= end };
}
