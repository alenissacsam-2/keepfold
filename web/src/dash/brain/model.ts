import { fmtDay, STATE_WORD } from '../home/model';
import { t, tn } from '../../i18n';
import { shownTitle } from '../../titleText';
import type { Home, Page } from '../store';

/* eslint-disable @typescript-eslint/no-explicit-any */
// What the Brain tab reads from the home data, as plain functions (the old dashboard script's lines 283-320, 2565-2590,
// 2640-2650). The home data is replaced, never mutated, so a model is made once per `home`.

export const STATES = ['solid', 'learning', 'needs_refresh', 'unverified', 'not_started'] as const;
export const STATE_GLYPH: Record<string, string> = { solid: 'solid', learning: 'half', needs_refresh: 'refresh', unverified: 'ring', not_started: 'empty' };
export const stateWord = (s: string | null | undefined, aiOnly?: boolean) => (s ? (s === 'solid' && aiOnly ? t('Practiced') : STATE_WORD[s] ?? s) : '');
export const KGROUPS: [string, string][] = [['concept', t('Concepts')], ['note', t('Notes')], ['project', t('Projects')], ['decision', t('Decisions')],
  ['chat', t('Chats')], ['youtube', t('YouTube')], ['person', t('People')], ['other', t('Other')]];

export type Lobe = { id: string; title: string; kind: string; count: number; slot?: number; archive?: boolean; [k: string]: any };
export type Brain3 = {
  version?: number; legend?: string; lobes: Lobe[]; tracts?: { a: number; b: number; n: number }[];
  nodes: { ids: string[]; xyz: string; lobe: string; weight: string; added?: Record<string, string>; born?: string };
  stem?: { sites: any[][]; shown: number; total: number; colors?: Record<string, string> };
  [k: string]: any;
};
export type Model = {
  home: Home; day: string; blob: Brain3 | null; pages: Map<string, Page>; gn: Map<string, any>; clusters: Map<string, { id: string; title: string; count: number }>;
  ids: Set<string>; deg: Map<string, number>;
};

const CHAT = new Set(['Claude', 'Gemini', 'Perplexity']);
const MEDIA = new Set(['YouTube', 'NotebookLM']);
/** The kind chips' group of a page. */
export function kindGroup(p: Page): string {
  if (p.kind === 'concept' || p.kind === 'domain' || p.kind === 'area') return 'concept';
  if (p.kind === 'note' || p.kind === 'project' || p.kind === 'decision' || p.kind === 'person') return p.kind;
  if (p.kind === 'resource') {
    const tags = (p.tags ?? []) as string[];
    if (CHAT.has(p.source)) return 'chat';
    if (MEDIA.has(p.source) || tags.includes('youtube') || tags.includes('notebooklm')) return 'youtube';
  }
  return 'other';
}
export const dateOf = (p: Page): string => String(p.date || p.updated || '');
export const fmtFull = (d: string) => (d ? `${fmtDay(d)} ${d.slice(0, 4)}` : '');

const cache = new WeakMap<Home, Model>();
export function modelOf(h: Home): Model {
  let m = cache.get(h);
  if (m) return m;
  const b = h.brain;
  // a blob the engine can draw: the ids, the positions and the lobes (an old one has none of them)
  const blob = b && b.nodes && Array.isArray(b.nodes.ids) && typeof b.nodes.xyz === 'string' && Array.isArray(b.lobes) ? (b as Brain3) : null;
  m = {
    home: h, day: h.day || String(h.as_of ?? '').slice(0, 10), blob,
    pages: new Map((h.pages ?? []).map((p) => [p.id, p])),
    gn: new Map(((h.graph?.nodes ?? []) as any[]).map((n) => [n.id, n])),
    clusters: new Map(((h.clusters ?? []) as any[]).map((c) => [c.id, c])),
    ids: new Set(blob ? blob.nodes.ids : []), deg: new Map(),
  };
  // undirected link degree, for "top pages" lists
  const seen = new Set<string>();
  for (const p of h.pages ?? []) {
    for (const t of (p.links ?? []) as string[]) {
      if (t === p.id || !m.pages.has(t)) continue;
      const key = p.id < t ? p.id + '\n' + t : t + '\n' + p.id;
      if (seen.has(key)) continue;
      seen.add(key);
      m.deg.set(p.id, (m.deg.get(p.id) || 0) + 1);
      m.deg.set(t, (m.deg.get(t) || 0) + 1);
    }
  }
  cache.set(h, m);
  return m;
}

export const stateOf = (m: Model, id: string): string | null => m.gn.get(id)?.state ?? null;
export const aiOnlyOf = (m: Model, id: string): boolean => !!m.gn.get(id)?.ai_only;
export const topPagesOf = (m: Model, lobeId: string, n: number): Page[] =>
  m.home.pages.filter((p) => p.cluster === lobeId).sort((a, b) => (m.deg.get(b.id) || 0) - (m.deg.get(a.id) || 0) || String(a.title).localeCompare(String(b.title))).slice(0, n);

/** When a page was last touched, as the Galaxy orders and rings it (its update, else its date). */
export const touchedOf = (p: Page): string => String(p.updated || p.date || '');
/** How long ago a day was, as words ("today", "3 days ago", "2 months ago"), for `today` (both YYYY-MM-DD): a fold over a
 *  page's own date, nothing stored. Empty when either is not a day; a day in the future reads "today". */
export function touchedAgo(day: string, today: string): string {
  const n = Math.round(dayNum(today) - dayNum(day));
  if (isNaN(n)) return '';
  if (n <= 0) return t('today');
  if (n === 1) return t('yesterday');
  if (n < 60) return tn(n, '{n} day ago', '{n} days ago');
  return n < 730 ? tn(Math.round(n / 30), '{n} month ago', '{n} months ago') : tn(Math.round(n / 365), '{n} year ago', '{n} years ago');
}
/** The Galaxy's order for the pages of a topic: newest touched first, ties by title. */
export const recentPagesOf = (m: Model, lobeId: string, n: number): Page[] =>
  m.home.pages.filter((p) => p.cluster === lobeId).sort((a, b) => (touchedOf(a) < touchedOf(b) ? 1 : touchedOf(a) > touchedOf(b) ? -1 : String(a.title).localeCompare(String(b.title)))).slice(0, n);

/** The pages as the engine takes them. */
export const enginePages = (m: Model) => m.home.pages.map((p) => ({
  id: p.id, title: shownTitle(p.title), kind: p.kind, cluster: p.cluster, links: p.links, date: p.date, updated: p.updated,
  group: kindGroup(p), state: stateOf(m, p.id), r: m.gn.get(p.id)?.r, private: !!p.private,
}));

export const siteWords = (n: { category?: string; visits?: number; private?: boolean }): string[] =>
  [t('Website'), String(n.category || 'other').replace(/-/g, ' '), tn(+(n.visits ?? 0), '{n} visit', '{n} visits')].concat(n.private ? [t('private')] : []);

/** The outline's regions. */
export const REGIONS: [string, string][] = [['topic', t('Topics')], ['domain', t('Study subjects')], ['group', t('Routines, projects and the rest')], ['archive', t('Unsorted chats')]];
export const regionOf = (l: Lobe) => (l.archive ? 'archive' : l.kind === 'topic' || l.kind === 'domain' ? l.kind : 'group');

/** The Unsorted chats ring: two parts that add up to it, coding kept apart. */
export function ringWords(h: Home): string {
  const r = h.ring;
  if (!r) return '';
  return t('Unsorted chats: {total}. Waiting for you: {waiting}. No topic yet: {none}. Coding sessions are kept apart: {coding}.', { total: r.waiting + r.no_topic, waiting: r.waiting, none: r.no_topic, coding: r.coding });
}

/** The legend's lines for a mode and a stem (the old dashboard script's renderLegend). */
export const MODE_LINES: Record<string, string> = {
  activity: t('A halo marks a page saved or changed in the last 7 days.'),
  mastery: t('Concepts take their state; study topics are tinted from Needs refresh to Solid; other topics are grey.'),
  growth: t('Pages appear month by month, dated by the source, not by when it was saved.'),
  memory: t('A concept glows by how well it is remembered today: fresh is bright, fading is dim. A hollow ring: no review yet. Other pages step back.'),
};

export function decode(b64: string, kind: 'f32' | 'u16'): Float32Array | Uint16Array {
  const s = atob(b64), u = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i);
  return kind === 'f32' ? new Float32Array(u.buffer) : new Uint16Array(u.buffer);
}

// The map's vocabulary: shape = kind, border = the page's time state. The words are the legend's.
export const SHAPES: [string, string][] = [['concept', 'circle'], ['note', 'square'], ['project', 'hexagon'], ['decision', 'diamond'], ['chat', 'triangle']];
export const shapeOf = (p: Page): string => SHAPES.find((x) => x[0] === kindGroup(p))?.[1] ?? 'circle';
export const dayNum = (d: unknown) => (typeof d === 'string' && /^\d{4}-\d\d-\d\d/.test(d) ? Date.parse(d.slice(0, 10) + 'T00:00:00Z') / 864e5 : NaN);
/** recent (touched in the last 7 days), superseded (a page says it was replaced) or expiring (a review or expiry date within 14 days, or past); else null. */
export function borderOf(p: Page, today: string): 'recent' | 'superseded' | 'expiring' | null {
  const pr = (p.props ?? {}) as Record<string, unknown>, now = dayNum(today);
  if (pr.superseded_by || pr.status === 'superseded') return 'superseded';
  const due = dayNum(pr.expires ?? pr.expiry ?? pr.review_on);
  if (!isNaN(due) && !isNaN(now) && due - now <= 14) return 'expiring';
  const t = dayNum(p.updated ?? p.date);
  return !isNaN(t) && !isNaN(now) && now - t <= 7 && now - t >= 0 ? 'recent' : null;
}

/** What the title over the stage counts: the pages drawn, the topics with a page, the links between pages. */
export function stageCounts(m: Model): { pages: number; topics: number; links: number } {
  let ends = 0;
  for (const n of m.deg.values()) ends += n;
  return { pages: m.ids.size, topics: m.blob ? m.blob.lobes.filter((l) => l.count > 0 && !l.archive).length : 0, links: ends / 2 };
}
