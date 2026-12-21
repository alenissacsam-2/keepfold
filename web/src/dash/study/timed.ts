// The timed paper's clock and score rows, as plain functions: no words, no DOM, no i18n, so node --test runs this file as is.
// A sitting is a list of sections run one after another. Time is never counted tick by tick: the left-over time is worked out from
// the wall clock, so a sleeping tab or a late timer cannot drift it, and a section that ran out while the tab slept is closed
// on the next look (one after the other, each at its own end).
export type Section = { id: string; minutes: number };
export type Sitting = {
  sections: Section[];
  /** The section being sat. */
  at: number;
  /** When it began (ms, the wall clock); a section that ran out begins the next at the moment it ended. */
  since: number;
  /** Seconds used per section, in order; a section not reached has none. */
  spent: number[];
  /** Every section is over, ended by time or stopped. */
  over: boolean;
};
export type Trend = Record<string, { day: string; correct: number; total: number; seconds: number }[]>;

const budget = (s: Sitting, i = s.at) => s.sections[i].minutes * 60;

export const begin = (sections: Section[], now: number): Sitting => ({ sections, at: 0, since: now, spent: [], over: sections.length === 0 });

/** Seconds left in the current section, 0 once it ran out. */
export const left = (s: Sitting, now: number): number => (s.over ? 0 : Math.max(0, Math.ceil(budget(s) - (now - s.since) / 1000)));

/** The sitting with the current section closed at `now` after `used` seconds: the next one starts at `since`, or the sitting is over. */
function close(s: Sitting, used: number, since: number): Sitting {
  const spent = [...s.spent, Math.max(0, Math.min(budget(s), Math.round(used)))];
  return s.at + 1 >= s.sections.length ? { ...s, spent, over: true } : { ...s, spent, at: s.at + 1, since };
}

/** Close every section whose time has run out by `now` (the wall clock). The same object back when nothing ran out. */
export function sync(s: Sitting, now: number): Sitting {
  let cur = s;
  while (!cur.over && (now - cur.since) / 1000 >= budget(cur)) cur = close(cur, budget(cur), cur.since + budget(cur) * 1000);
  return cur;
}

/** Done with this section before its time: the next one starts now. */
export const next = (s: Sitting, now: number): Sitting => (s.over ? s : close(s, (now - s.since) / 1000, now));

/** Stop the paper: the current section ends here, the ones after it are not sat. */
export const stop = (s: Sitting, now: number): Sitting => (s.over ? s : { ...close(s, (now - s.since) / 1000, now), over: true });

/** m:ss, or h:mm:ss past an hour. */
export function clock(sec: number): string {
  const n = Math.max(0, Math.floor(sec)), h = Math.floor(n / 3600), m = Math.floor((n % 3600) / 60), s = n % 60;
  return `${h ? `${h}:${String(m).padStart(2, '0')}` : m}:${String(s).padStart(2, '0')}`;
}

/** The sections that were sat (they have time spent), with the seconds each used: the rows the score form asks for. */
export const sat = (s: Sitting): { id: string; seconds: number }[] => s.spent.flatMap((seconds, i) => (seconds > 0 ? [{ id: s.sections[i].id, seconds }] : []));

export type Marks = Record<string, { correct: string; total: string }>;
/** The POST body from the typed marks, or the id of the first section whose marks are not whole numbers (total at least 1, correct up to it). Sections with nothing typed are left out. */
export function body(rows: { id: string; seconds: number }[], marks: Marks): { sections: Record<string, { correct: number; total: number; seconds: number }> } | { bad: string } | { none: true } {
  const sections: Record<string, { correct: number; total: number; seconds: number }> = {};
  for (const r of rows) {
    const m = marks[r.id], blank = !m || (m.correct.trim() === '' && m.total.trim() === '');
    if (blank) continue;
    const correct = Number(m.correct), total = Number(m.total);
    if (!/^\d+$/.test(m.correct.trim()) || !/^\d+$/.test(m.total.trim()) || total < 1 || correct > total) return { bad: r.id };
    sections[r.id] = { correct, total, seconds: r.seconds };
  }
  return Object.keys(sections).length ? { sections } : { none: true };
}

export type Point = { pct: number; pace: number; day: string; text: string };
/** One section's trend, oldest first: the share right (0 to 100), the seconds a question took, and the marks as typed. */
export const points = (rows: Trend[string] | undefined): Point[] =>
  (rows ?? []).filter((r) => r.total > 0).map((r) => ({ pct: Math.round((100 * r.correct) / r.total), pace: Math.round(r.seconds / r.total), day: r.day, text: `${r.correct}/${r.total}` }));
