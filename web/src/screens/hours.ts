/** What AI apps kept today (the server's `learned` groups, newest first inside each app) as one day log: every item in time order,
 *  grouped by the hour it was kept. Pure: no imports, so a node test reads it. */
export type Learned = { session: string | number; client: string; rows: { text: string; id: string; time: string }[] }[];
export type Kept = { time: string; text: string; id: string; client: string; session: string | number };
export type Hour = { hour: string; rows: Kept[] };

export function byHour(learned: Learned): Hour[] {
  const all: Kept[] = learned.flatMap((g) => g.rows.map((r) => ({ ...r, client: g.client, session: g.session })));
  // the server lists newest first: reversing before a stable sort keeps the items of one minute in the order they were kept
  all.reverse().sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
  const out: Hour[] = [];
  for (const k of all) {
    const hour = `${k.time.slice(0, 2)}:00`;
    const last = out[out.length - 1];
    if (last && last.hour === hour) last.rows.push(k);
    else out.push({ hour, rows: [k] });
  }
  return out;
}
