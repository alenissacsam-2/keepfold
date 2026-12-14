/* AI-app calls as the X-ray already reports them (GET /api/xray: per app its calls, newest first, each with `ts` and the blocks it
   served). R3c reads it three ways: Setup's first call, Connect's "Borrowed this week" ledger and the paste card's confirmation.
   No new server field: the answer is read, never written, and a failed read just shows nothing (the polling stays quiet).
   Counts are of the calls the X-ray keeps per app (its last 20), so a busy app's week is a lower bound. */
import { useEffect, useState } from 'react';
import { api } from '../api';
import { announce } from '../feedback';
import { fmt, t, tn } from '../i18n';

export type Call = { client: string; ts: string; lines: number };
export type Seen = { client: string; calls: Call[]; weekLines: number; weekCalls: number };
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type X = any;

const WEEK_MS = 7 * 86400e3;
const linesOf = (k: X) => ((k.served || []) as X[]).reduce((s: number, b: X) => s + ((b.items || []) as X[]).length, 0);

export function seenFrom(x: X, now = Date.now()): Seen[] {
  return ((x && x.clients) || []).map((c: X): Seen => {
    const calls: Call[] = ((c.calls || []) as X[]).filter((k) => typeof k.ts === 'string').map((k) => ({ client: String(c.client), ts: k.ts as string, lines: linesOf(k) }));
    const week = calls.filter((k) => now - new Date(k.ts).getTime() < WEEK_MS);
    return { client: String(c.client), calls, weekLines: week.reduce((s, k) => s + k.lines, 0), weekCalls: week.length };
  });
}

/** Does an X-ray app name (Claude Desktop, Cursor, ...) belong to a connect target? By label, else by id. */
export const same = (client: string, t: { id: string; label: string }) => {
  const c = client.toLowerCase();
  return c === t.label.toLowerCase() || c === t.id.toLowerCase() || c.replace(/[^a-z0-9]/g, '') === t.id.toLowerCase().replace(/[^a-z0-9]/g, '');
};

/** The X-ray's calls per app: read at once, then every `ms` while the page shows (`on`). null until the first answer (or if it never comes). */
export function useCalls(on = true, ms = 4000): Seen[] | null {
  const [seen, setSeen] = useState<Seen[] | null>(null);
  useEffect(() => {
    if (!on) return undefined;
    let dead = false;
    const look = () => {
      if (document.hidden) return;
      api('/api/xray', undefined, false, true).then((x) => { if (!dead) setSeen(seenFrom(x)); }, () => {});
    };
    look();
    const t = window.setInterval(look, ms);
    return () => { dead = true; clearInterval(t); };
  }, [on, ms]);
  return seen;
}

export const hm = (ts: string) => { const t = new Date(ts); return `${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`; };
export const dayMonth = (ts: string | number | Date) => fmt.date(ts, { day: 'numeric', month: 'short' });
export const heard = (c: Call) => tn(c.lines, '{client} asked Keepfold at {time} and got {n} line.', '{client} asked Keepfold at {time} and got {n} lines.', { client: c.client, time: hm(c.ts) });
export const say = (c: Call) => announce(heard(c));

export const isToday = (ts: string) => new Date(ts).toDateString() === new Date().toDateString();
/** A call in one line: today's says the time, an older one the day. */
export const heardWhen = (c: Call) => (isToday(c.ts) ? heard(c) : tn(c.lines, '{client} last asked Keepfold on {day} and got {n} line.', '{client} last asked Keepfold on {day} and got {n} lines.', { client: c.client, day: dayMonth(c.ts) }));
