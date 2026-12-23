import type { Home, Page } from '../store';
import { feedItems, feedKey, isDay, regionColor, todayOf } from './model';
import { pageTitle } from './chatTitle';
import { KIND_WORDS } from './words';

/* eslint-disable @typescript-eslint/no-explicit-any */
// What Home's tiles say, as plain functions over the home data: counts, days and ids, never words (the tiles word them).

const DAY_MS = 864e5;
const ymd = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const utc = (day: string) => Date.parse(day + 'T00:00:00Z');
/** Minutes a review, or a line, takes: a rough guess, so the number is about right and never exact. */
export const MIN_PER_REVIEW = 2, MIN_PER_LINE = 0.5;
export const minutesFor = (reviews: number, lines: number) => Math.max(1, Math.round(reviews * MIN_PER_REVIEW + lines * MIN_PER_LINE));

/* ---- Due today: this week, a bar a day ---- */
/** A test's name as the tiles show it: the company (or the id) and its kind, "Acme, online test". A kind the name already holds ("Practice OA" with kind oa) is not said twice, and the code oa reads OA. */
export function examTitle(a: any): string {
  const name = String(a.company || a.id), kind = a.kind ? String(a.kind) : '';
  const said = !kind || name.toLowerCase().split(/[^\p{L}\p{N}]+/u).includes(kind.toLowerCase());
  return said ? name : `${name}, ${kind.toLowerCase() === 'oa' ? 'OA' : kind}`;
}
/** One thing due: a plan item (`plan`, with its state and the planner's reason) or a dated one (a test, an open loop, a decision to look at again) that is due today or late. */
export type DueRow = { id: string; title: string; color: string | null; kind: 'plan' | 'test' | 'loop' | 'review'; state?: string; why?: string; late?: boolean };
export type Due = { count: number; reviews: number; days: { day: string; n: number }[]; todayAt: number; rows: DueRow[] };

/** The things due this week by day (Monday first): today's plan, and the dated things (tests, loops, decisions to revisit) on their days. */
export function dueWeek(h: Home, byId: Map<string, Page>): Due {
  const today = todayOf(h), start = utc(today) - ((new Date(utc(today)).getUTCDay() + 6) % 7) * DAY_MS;
  const dated: { id: string; title: string; day: string; kind: DueRow['kind'] }[] = [
    ...((h.exams || h.assessments || []) as any[]).filter((a) => isDay(a.date) && (a.days_left ?? 0) >= 0).map((a) => ({ id: a.id, title: examTitle(a), day: String(a.date).slice(0, 10), kind: 'test' as const })),
    ...((h.loops || []) as any[]).filter((l) => isDay(l.due)).map((l) => ({ id: l.id, title: l.title, day: String(l.due).slice(0, 10), kind: 'loop' as const })),
    ...((h.follow_ups || []) as any[]).filter((f) => isDay(f.review_on)).map((f) => ({ id: f.id, title: f.title, day: String(f.review_on).slice(0, 10), kind: 'review' as const })),
  ];
  const plan = ((h.today || []) as any[]).map((i) => ({ id: i.id as string, title: i.title as string, day: today, kind: 'plan' as const, state: i.state as string | undefined, why: i.why as string | undefined }));
  const days = Array.from({ length: 7 }, (_, i) => {
    const day = ymd(start + i * DAY_MS);
    return { day, n: dated.filter((d) => d.day === day).length + (day === today ? plan.length : 0) };
  });
  // a loop or decision already overdue is due today too
  const late = dated.filter((d) => d.day < today);
  const rows = [...plan, ...dated.filter((d) => d.day === today), ...late].map((r): DueRow => ({ ...r, color: regionColor(h, byId.get(r.id)?.cluster), late: r.day < today }));
  const at = days.findIndex((d) => d.day === today);
  if (at >= 0) days[at].n += late.length;
  return { count: rows.length, reviews: plan.length, days, todayAt: at, rows };
}

/* ---- Just kept: the newest pages ---- */
export type Kept = { id: string; title: string; kind: string; source: string | null; ts: string | null };

/** Generated week and month pages are not something the learner kept: the real pages go first and one digest, the newest, may close the list. */
const calm = (all: Kept[], limit: number) => [...all.filter((k) => k.kind !== 'rollup'), ...all.filter((k) => k.kind === 'rollup').slice(0, 1)].slice(0, limit);

/** The newest pages: by the stamp the brain first saw them (brain.nodes.added), else the pages saved today, else the most recently dated. A source that
 *  holds only digests gives way to the next one; digests alone show only when nothing else was kept. */
export function keptItems(h: Home, byId: Map<string, Page>, limit = 4): Kept[] {
  const add = (p: Page, ts: string | null): Kept => ({ id: p.id, title: pageTitle(p.title, p.body), kind: p.kind, source: p.source ? String(p.source) : null, ts });
  const added = h.brain?.nodes?.added as Record<string, string> | undefined;
  const dated = (p: Page) => String(p.updated || p.date || '');
  const sources: (() => Kept[])[] = [
    () => Object.entries(added ?? {}).filter(([id]) => byId.has(id)).sort((a, b) => (a[1] < b[1] ? 1 : -1)).slice(0, limit * 3).map(([id, ts]) => add(byId.get(id)!, ts)),
    () => ((h.today_ids || []) as string[]).filter((id) => byId.has(id)).slice(0, limit * 3).map((id) => add(byId.get(id)!, null)),
    () => h.pages.filter((p) => dated(p)).sort((a, b) => dated(b).localeCompare(dated(a))).slice(0, limit * 3).map((p) => add(p, null)),
  ];
  let digests: Kept[] = [];
  for (const [i, source] of sources.entries()) {
    if (i === 0 && !added) continue;
    const out = calm(source(), limit);
    if (out.some((k) => k.kind !== 'rollup')) return out;
    if (!digests.length) digests = out;
  }
  return digests;
}

/* ---- Your brain grew: the pages the brain took in over the last week, and the links between them ---- */
export type Growth = { n: number; topic: string | null; dots: { x: number; y: number; hue: number; fresh: boolean }[]; links: [number, number][] };
const WEEK_MS = 7 * DAY_MS, HOUR_MS = 36e5, DRAWN = 28, HUES = 5;
// FNV-1a, then murmur's final mix so a short id spreads over the whole range: a number in [0, 1)
const hash = (s: string) => {
  let x = 2166136261;
  for (let i = 0; i < s.length; i++) x = Math.imul(x ^ s.charCodeAt(i), 16777619);
  x = Math.imul(x ^ (x >>> 16), 2246822507);
  x = Math.imul(x ^ (x >>> 13), 3266489909);
  return ((x ^ (x >>> 16)) >>> 0) / 4294967296;
};
const stamp = (ts: string) => Date.parse(/Z$|[+-]\d\d:?\d\d$/.test(ts) ? ts : ts + 'Z');

/** From `brain.nodes.added`: null when the brain carries no stamps. A dot sits near its topic's own spot (a hash of the topic) and moves a little
 *  by a hash of its id, so a page keeps its place; the one kept in the last hour is the fresh one. */
export function weekGrowth(h: Home, byId: Map<string, Page>, now = Date.now()): Growth | null {
  const added = h.brain?.nodes?.added as Record<string, string> | undefined;
  if (!added) return null;
  const fresh = Object.entries(added).filter(([id, ts]) => byId.has(id) && now - stamp(ts) < WEEK_MS).sort((a, b) => (a[1] < b[1] ? 1 : -1));
  const drawn = fresh.slice(0, DRAWN).map(([id]) => byId.get(id)!);
  const stampOf = new Map(fresh);
  const index = new Map(drawn.map((p, i) => [p.id, i]));
  const lobes = (h.clusters ?? []).map((c) => c.id); // a topic keeps its hue by its place in the list
  const dots = drawn.map((p) => {
    const lobe = p.cluster ?? '';
    return {
      x: 0.1 + 0.8 * (0.6 * hash('x' + lobe) + 0.4 * hash('x' + p.id)), y: 0.12 + 0.76 * (0.6 * hash('y' + lobe) + 0.4 * hash('y' + p.id)),
      hue: Math.max(0, lobes.indexOf(lobe)) % HUES, fresh: now - stamp(stampOf.get(p.id)!) < HOUR_MS,
    };
  });
  const links: [number, number][] = drawn.flatMap((p, i) => (p.links ?? []).flatMap((id: string) => (index.has(id) && index.get(id)! > i ? [[i, index.get(id)!] as [number, number]] : [])));
  const by = new Map<string, number>();
  for (const [id] of fresh) { const c = byId.get(id)!.cluster; if (c) by.set(c, (by.get(c) ?? 0) + 1); }
  const top = [...by.entries()].sort((a, b) => b[1] - a[1])[0]?.[0];
  return { n: fresh.length, topic: (h.clusters ?? []).find((c) => c.id === top)?.title ?? null, dots, links };
}

/* ---- This week: a dot for each thing kept, a column for each day, one of five hues for each kind ---- */
export type WeekDots = { days: { day: string; hues: number[]; earlier: boolean }[]; legend: { hue: number; kind: string }[]; total: number };

/** The last seven days of the feed (today and this week, de-duplicated), laid out Monday first like the due bars above them: a weekday after today's holds that day of the week before
 *  (`earlier`), so every day sits in the column of its name. The four most common kinds take hues 0 to 3, the rest share the fifth. */
export function weekDots(h: Home, personal: boolean): WeekDots | null {
  const seen = new Set<string>(), items: any[] = [];
  for (const i of [...feedItems(h, 'today', personal), ...feedItems(h, 'week', personal)]) if (isDay(i.day) && !seen.has(feedKey(i))) { seen.add(feedKey(i)); items.push(i); }
  if (!items.length) return null;
  const count = new Map<string, number>();
  // kinds with no word of their own share one Other hue, so the key never says Other twice
  const kindOf = (k: string) => (k in KIND_WORDS ? k : '');
  for (const i of items) count.set(kindOf(i.kind), (count.get(kindOf(i.kind)) ?? 0) + 1);
  const kinds = [...count.entries()].sort((a, b) => b[1] - a[1]).map(([k]) => k);
  const hueOf = (k: string) => Math.min(kinds.indexOf(k), HUES - 1);
  const end = utc(todayOf(h)), monday = end - ((new Date(end).getUTCDay() + 6) % 7) * DAY_MS;
  const days = Array.from({ length: 7 }, (_, n) => ymd(end - (6 - n) * DAY_MS)).sort((a, b) => ((new Date(utc(a)).getUTCDay() + 6) % 7) - ((new Date(utc(b)).getUTCDay() + 6) % 7)).map((day) => ({
    day, earlier: utc(day) < monday, hues: items.filter((i) => String(i.day).slice(0, 10) === day).map((i) => hueOf(kindOf(i.kind))).sort().slice(0, 5),
  }));
  const used = [...new Set(days.flatMap((d) => d.hues))].sort();
  return { days, total: days.reduce((a, d) => a + d.hues.length, 0), legend: used.map((hue) => ({ hue, kind: hue < HUES - 1 || kinds.length <= HUES ? kinds[hue] : '' })) };
}

/* ---- On this day: pages dated this day of an earlier year ---- */
export type Anniversary = { years: number; page: Page; pages: number };

/** The newest earlier year that has pages dated this month and day: its newest page, and how many pages that day. */
export function onThisDay(h: Home): Anniversary | null {
  const today = todayOf(h);
  if (!isDay(today)) return null;
  const md = today.slice(5, 10), y = +today.slice(0, 4);
  let best: { year: number; pages: Page[] } | null = null;
  for (const p of h.pages) {
    const d = isDay(p.date) ? String(p.date).slice(0, 10) : '';
    if (!d || d.slice(5) !== md || +d.slice(0, 4) >= y) continue;
    const year = +d.slice(0, 4);
    if (!best || year > best.year) best = { year, pages: [p] };
    else if (year === best.year) best.pages.push(p);
  }
  return best ? { years: y - best.year, page: best.pages[0], pages: best.pages.length } : null;
}

/** The minutes shown for today's reviews, in the lead line and on the review button alike: what is due plus the lines waiting for a click. */
export const dueMinutes = (d: Due, lines: number) => minutesFor(d.count, lines);

/* ---- Pick up: the chat or note worked in last ---- */
/** The newest chat or note by its last change (else its day), digests left out: where a person left off. */
export function lastWorked(h: Home): Page | null {
  const at = (p: Page) => String(p.updated || p.date || '');
  return h.pages.filter((p) => (p.kind === 'chat' || p.kind === 'note') && at(p)).sort((a, b) => at(b).localeCompare(at(a)))[0] ?? null;
}
