import { t } from '../i18n';
import type { Home, Page } from './store';

// shortcut: a linear scan over a precomputed lower-case index; ~5k pages scan in tens of ms (as
// the old dashboard script). The index is built once per `pages` array, so a delta that changes the pages
// builds a new one and one that does not reuses it.
type Hay = { p: Page; t: string; a: string; s: string; b: string };
const index = new WeakMap<Page[], Hay[]>();
function hay(pages: Page[]): Hay[] {
  let h = index.get(pages);
  if (!h) {
    h = pages.map((p) => ({
      p, t: String(p.title ?? '').toLowerCase(),
      a: [].concat((p.props?.aliases as never) || []).join(' ').toLowerCase(),
      s: String(p.summary ?? '').toLowerCase(), b: String(p.body ?? '').toLowerCase(),
    }));
    index.set(pages, h);
  }
  return h;
}

export type Hit = { h: Hay; words: string[]; score: number };
export function search(home: Home, q: string): Hit[] {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  const hits: Hit[] = [];
  for (const h of hay(home.pages ?? [])) {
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
  return hits.sort((x, y) => y.score - x.score || String(x.h.p.title).localeCompare(String(y.h.p.title)));
}

/** The line under a hit: the body around the first match, without [[ ]] and Markdown punctuation. */
export function snippet({ h, words }: Hit): string {
  const i = Math.min(...words.map((w) => h.b.indexOf(w)).filter((j) => j >= 0));
  if (!isFinite(i)) return String(h.p.summary ?? '');
  const s = String(h.p.body ?? '').slice(Math.max(0, i - 40), i + 100)
    .replace(/\[\[(?:[^\]|]*\|)?([^\]]*)\]\]/g, '$1').replace(/[#*_`>|]/g, '').replace(/\s+/g, ' ').trim();
  return (i > 40 ? '…' : '') + s + '…';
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
  track: t('Track'), session: t('Session'), loop: t('Loop'), person: t('Person'),
};
export const kindWord = (k: string) => KIND_WORD[k] || k;
