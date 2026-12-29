import { t } from '../i18n';
import { searchText, sentenceAround } from '../title';
import type { Home, Page } from './store';

// shortcut: a linear scan over a precomputed lower-case index; ~5k pages scan in tens of ms (as
// the old dashboard script). The index is built once per `pages` array, so a delta that changes the pages
// builds a new one and one that does not reuses it. The body it reads is the page's text without its importer header lines (title.ts).
// The live app's rows carry no body (they would be most of the notes folder): there `b` is empty, and the pages whose text holds the words come from the
// server (POST /api/home/find, `Found`), which the caller passes in and which only adds pages the title, alias and summary scan did not find. A snapshot has the bodies.
type Hay = { p: Page; t: string; a: string; s: string; b: string };
const index = new WeakMap<Page[], Map<string, Hay>>();
function hay(pages: Page[]): Map<string, Hay> {
  let h = index.get(pages);
  if (!h) {
    h = new Map(pages.map((p) => [p.id, {
      p, t: String(p.title ?? '').toLowerCase(),
      a: [].concat((p.props?.aliases as never) || []).join(' ').toLowerCase(),
      s: String(p.summary ?? '').toLowerCase(), b: searchText(String(p.body ?? '')).toLowerCase(),
    }]));
    index.set(pages, h);
  }
  return h;
}

export type Found = { id: string; snippet: string };
export type Hit = { h: Hay; words: string[]; score: number; snip?: string };
export function search(home: Home, q: string, found: Found[] = []): Hit[] {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const hits: Hit[] = [];
  const all = hay(home.pages ?? []);
  for (const h of all.values()) {
    let score = 0;
    for (const w of words) {
      const s = h.t.includes(w) ? 4 : h.a.includes(w) ? 3 : h.s.includes(w) ? 2 : h.b.includes(w) ? 1 : 0;
      if (!s) {
        score = -1;
        break;
      }
      score += s;
    }
    if (score >= 0) hits.push({ h, words, score });
  }
  hits.sort((x, y) => y.score - x.score || String(x.h.p.title).localeCompare(String(y.h.p.title)));
  const seen = new Set(hits.map((x) => x.h.p.id));
  for (const f of found) { // the server's best-first order, after the pages found here
    const h = all.get(f.id);
    if (h && !seen.has(f.id)) hits.push({ h, words, score: 1, snip: f.snippet });
  }
  return hits;
}

/** The line under a hit: the sentence of the page that matched, never its header lines or Markdown marks. */
export function snippet({ h, words, snip }: Hit): string {
  return snip || sentenceAround(searchText(String(h.p.body ?? '')), words) || String(h.p.summary ?? '');
}

/** The Help table's `keepfold` commands (the rows of help.commands_md). */
const cmds = new WeakMap<object, { cmd: string; desc: string }[]>();
export function commandRows(home: Home): { cmd: string; desc: string }[] {
  const src = home.help?.commands_md;
  if (!src) return [];
  let out = cmds.get(home.help!);
  if (!out) {
    out = [];
    for (const line of src.split('\n')) {
      const m = /^\|\s*`([^`]+)`\s*\|\s*(.*?)\s*\|?\s*$/.exec(line);
      if (m && /^\/?keepfold\b/.test(m[1])) out.push({ cmd: m[1], desc: m[2].replace(/[`*]/g, '') });
    }
    cmds.set(home.help!, out);
  }
  return out;
}

const KIND_WORD: Record<string, string> = {
  concept: t('Concept'), domain: t('Domain'), area: t('Area'), project: t('Project'), resource: t('Resource'), note: t('Note'), decision: t('Decision'),
  journal: t('Journal'), me: t('About me'), mistake: t('Mistake'), problem: t('Problem'), assessment: t('Assessment'), application: t('Application'),
  track: t('Track'), session: t('Session'), loop: t('Loop'), person: t('Person'), chat: t('Chat'), rollup: t('Rollup'), browse: t('Browsing'),
};
export const kindWord = (k: string) => KIND_WORD[k] || k;
