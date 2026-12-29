// Who matters now, for Home's People tile: a plain function over the pages already in the Home payload (no route, no new data).
// A person is "in" a page when the page links to them (`links`) or names them (their full title, or a first name no one else shares) in its
// title, summary or body. The live app's rows carry no body: its server reads the names in the full text (home_pages.mentioned) and sends `mentions`; a snapshot's rows are read here. Only pages of the last week or month count, so a page a night run or an import touched does not rank anyone.

type P = { id: string; title: string; kind: string; summary?: string | null; body?: string; links?: string[] | null; date?: string | null; updated?: string | null };
export type Ranked<T extends P = P> = { page: T; week: number; month: number; linked: number };

const DAY_MS = 864e5;
const NOT_PEOPLE = new Set(['person', 'rollup', 'browse']); // generated or private-ish pages are not a sign someone matters
const day = (p: P) => { const d = String(p.date || p.updated || '').slice(0, 10); return /^\d{4}-\d{2}-\d{2}$/.test(d) ? Date.parse(d + 'T00:00:00Z') : NaN; };
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
// a name ends where a letter, mark or digit ends (so "Dev" is not in "Device", and a Devanagari name keeps its vowel signs)
const edge = (s: string) => `(?<![\\p{L}\\p{M}\\p{N}])${s}(?![\\p{L}\\p{M}\\p{N}])`;

/** The names that point at each person: their full title, and their first name when at least 3 letters and no other person's. */
export function namesOf(people: P[]): Map<string, string> {
  const out = new Map<string, string>(), first = new Map<string, string[]>();
  for (const p of people) {
    const full = p.title.trim().toLowerCase();
    if (full) out.set(full, p.id);
    const f = full.split(/\s+/)[0];
    if (f && f !== full && Array.from(f).length >= 3) first.set(f, [...(first.get(f) ?? []), p.id]);
  }
  for (const [f, ids] of first) if (ids.length === 1 && !out.has(f)) out.set(f, ids[0]);
  return out;
}

/** The pattern of every name, longest first, each standing alone; null when there is none. */
const nameRegex = (names: Map<string, string>) => (names.size ? new RegExp(edge(`(${[...names.keys()].sort((a, b) => b.length - a.length).map(esc).join('|')})`), 'giu') : null);

/** The people `text` names, each once, in order (the server's `mentioned` does the same: tests/fixtures/people_mentions.json holds the cases both pass). */
export function namedIn(text: string, names: Map<string, string>): string[] {
  const re = nameRegex(names);
  return re ? [...new Set([...text.matchAll(re)].map((m) => names.get(m[1].toLowerCase())).filter((id): id is string => !!id))] : [];
}

/** Every person page not in `hidden`, best first: this week's mentions, then this month's, then all pages that link to them, then the page order. */
export function rankPeople<T extends P>(pages: T[], today: string, hidden: ReadonlySet<string> = new Set(), mentions?: Record<string, string[]>): Ranked<T>[] {
  const people = pages.filter((p) => p.kind === 'person' && !hidden.has(p.id));
  if (!people.length) return [];
  const names = namesOf(pages.filter((p) => p.kind === 'person')), now = Date.parse(today + 'T00:00:00Z');
  const re = nameRegex(names);
  const tally = new Map(people.map((p) => [p.id, { week: 0, month: 0, linked: 0 }]));
  for (const p of pages) {
    if (NOT_PEOPLE.has(p.kind)) continue;
    const at = day(p), age = isNaN(at) || isNaN(now) ? Infinity : (now - at) / DAY_MS;
    const near = age < 30 && age > -2; // a page dated a day or two ahead (a plan) still counts as now
    const named = new Set<string>(p.links ?? []);
    const linkedHere = new Set(named);
    if (near && mentions) for (const id of mentions[p.id] ?? []) named.add(id);
    else if (near && re) for (const m of `${p.title}\n${p.summary ?? ''}\n${p.body ?? ''}`.matchAll(re)) { const id = names.get(m[1].toLowerCase()); if (id) named.add(id); }
    for (const id of named) {
      const c = tally.get(id);
      if (!c) continue;
      if (linkedHere.has(id)) c.linked++;
      if (near) { c.month++; if (age < 7) c.week++; }
    }
  }
  return people.map((page, i) => ({ page, i, ...tally.get(page.id)! })).sort((a, b) => b.week - a.week || b.month - a.month || b.linked - a.linked || a.i - b.i).map(({ page, week, month, linked }) => ({ page, week, month, linked }));
}
