// The only scale in the dashboard's charts: one linear function, no d3. A UTC day number or a UTC
// millisecond time goes in, a pixel comes out: x = (t - t0) / (t1 - t0) * width.
export const DAY = 864e5;
export const linear = (t0: number, t1: number, width: number) => (t: number) => (t1 === t0 ? 0 : ((t - t0) / (t1 - t0)) * width);

/** "2026-12-09..." as the UTC midnight of that day, in ms. */
export const utcDay = (s: string) => Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10));
/** The first UTC month start at or before t. */
export const floorMonth = (t: number) => { const d = new Date(t); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1); };
/** UTC month starts from t0 (floored to a month) to t1, every `step` months, by a small loop. */
export function monthTicks(t0: number, t1: number, step = 1): number[] {
  const out: number[] = [];
  const s = new Date(floorMonth(t0));
  for (let y = s.getUTCFullYear(), m = s.getUTCMonth(); Date.UTC(y, m, 1) <= t1; m += step) {
    if (m > 11) { y += Math.floor(m / 12); m %= 12; }
    out.push(Date.UTC(y, m, 1));
  }
  return out;
}
/** The number of months between two month starts. */
export const monthsBetween = (a: number, b: number) => { const x = new Date(a), y = new Date(b); return (y.getUTCFullYear() - x.getUTCFullYear()) * 12 + y.getUTCMonth() - x.getUTCMonth(); };
/** The smallest step (1, 2, 3, 4, 6, 12 months) that keeps labels at least `min` px apart. */
export const tickStep = (width: number, months: number, min = 56) => [1, 2, 3, 4, 6, 12].find((k) => (width * k) / Math.max(1, months) >= min) ?? 12;
