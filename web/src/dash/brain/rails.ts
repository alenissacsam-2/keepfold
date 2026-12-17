import { dayNum, modelOf, REGIONS, regionOf, touchedOf, type Model } from './model';
import type { Home, Page } from '../store';

// What needs the learner, as plain functions over the model the Brain tab already holds (so a locked Private
// switch shows no private page, exactly as the Outline does). Four short lists for the rail.
export type Topic = { id: string; title: string };
export type Rails = {
  week: (Topic & { n: number })[];
  lonely: { pages: Page[]; more: number };
  apart: { a: Topic; b: Topic }[];
  due: { pages: Page[]; more: number };
};
const SHOWN = 5;

const newestFirst = (a: Page, b: Page) => (touchedOf(a) < touchedOf(b) ? 1 : touchedOf(a) > touchedOf(b) ? -1 : String(a.title).localeCompare(String(b.title)));
const cut = (pages: Page[]) => ({ pages: pages.slice(0, SHOWN), more: Math.max(0, pages.length - SHOWN) });

/** The topics in the order the Outline lists them: its regions in turn, the brain's order inside each. */
export function topicsOf(m: Model): Topic[] {
  const lobes = m.blob ? m.blob.lobes.filter((l) => l.count > 0 && !l.archive) : [];
  return REGIONS.flatMap(([r]) => lobes.filter((l) => regionOf(l) === r).map((l) => ({ id: l.id, title: l.title })));
}

export function railsOf(home: Home): Rails {
  const m: Model = modelOf(home), pages = home.pages, topics = topicsOf(m);
  const size = new Map<string, number>(), week = new Map<string, number>(), now = dayNum(m.day);
  for (const p of pages) {
    const c = p.cluster ?? '';
    size.set(c, (size.get(c) ?? 0) + 1);
    const age = now - dayNum(p.updated);
    if (age >= 0 && age <= 7) week.set(c, (week.get(c) ?? 0) + 1);
  }
  const bySize = (a: Topic, b: Topic) => (size.get(b.id) ?? 0) - (size.get(a.id) ?? 0) || a.title.localeCompare(b.title);
  const thisWeek = topics.filter((x) => week.has(x.id))
    .sort((a, b) => week.get(b.id)! - week.get(a.id)! || bySize(a, b)).slice(0, 3).map((x) => ({ ...x, n: week.get(x.id)! }));

  // neighbours in the topic order, both among the 6 largest, with no link between their pages: at most 2 pairs
  const big = new Set(topics.slice().sort(bySize).slice(0, 6).map((x) => x.id));
  const linked = new Set<string>();
  for (const p of pages) for (const l of (p.links ?? []) as string[]) {
    const q = m.pages.get(l);
    if (q && p.cluster && q.cluster && p.cluster !== q.cluster) linked.add(p.cluster + '\n' + q.cluster).add(q.cluster + '\n' + p.cluster);
  }
  const apart: Rails['apart'] = [];
  for (let i = 0; i + 1 < topics.length; i++) {
    const a = topics[i], b = topics[i + 1];
    if (big.has(a.id) && big.has(b.id) && !linked.has(a.id + '\n' + b.id)) apart.push({ a, b });
  }
  const pairSize = (x: { a: Topic; b: Topic }) => (size.get(x.a.id) ?? 0) + (size.get(x.b.id) ?? 0);
  apart.sort((x, y) => pairSize(y) - pairSize(x));

  const dueOf = (p: Page): string => m.gn.get(p.id)?.next_due ?? '';
  const due = pages.filter((p) => p.kind === 'concept' && dueOf(p) && dueOf(p) <= m.day)
    .sort((a, b) => dueOf(a).localeCompare(dueOf(b)) || String(a.title).localeCompare(String(b.title)));
  return {
    week: thisWeek,
    lonely: cut(pages.filter((p) => (m.deg.get(p.id) ?? 0) === 0).sort(newestFirst)),
    apart: apart.slice(0, 2),
    due: cut(due),
  };
}
