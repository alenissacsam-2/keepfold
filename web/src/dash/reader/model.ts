import { fmtDay, isDay, loopPrompt } from '../home/model';
import { decode, modelOf, STATES, type Model } from '../brain/model';
import type { Home, Page } from '../store';
import { t, tn } from '../../i18n';

/* eslint-disable @typescript-eslint/no-explicit-any */
// What the reader reads from the home data, as plain functions (the old dashboard script's lines 283-320, 416-430, 480-540).

/** The prompt a page's Copy button gives: ids only, never a title. */
export function promptFor(p: Page): string {
  if (p.kind === 'project') return `/keepfold project ${p.id}`;
  if (p.kind === 'concept') return `/keepfold learn ${p.id}`;
  if (p.kind === 'loop') return loopPrompt(p.id);
  return `/keepfold about ${p.id}`;
}

export const obsidianUrl = (vault: string, path: string) => 'obsidian://open?vault=' + encodeURIComponent(vault) + '&file=' + encodeURIComponent(path);

const dayNum = (s: string) => Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)) / 864e5;
export function nextText(due: unknown, today: string): string {
  if (!isDay(due)) return t('no refresh scheduled');
  const n = Math.round(dayNum(due) - dayNum(today));
  return n > 0 ? tn(n, 'refresh in {n} day', 'refresh in {n} days') : n === 0 ? t('refresh due today') : tn(-n, 'due since {n} day', 'due since {n} days');
}

// the pages that link to one page, each with the line that does (the first one: `lines`, from the server, when the rows carry no body), computed once per page list
type Back = { p: Page; line: string };
const backs = new WeakMap<Page[], Map<string, Page[]>>();
export function backlinks(home: Home, id: string, lines: Record<string, string> = {}): Back[] {
  let by = backs.get(home.pages);
  if (!by) {
    by = new Map();
    for (const p of home.pages) for (const t of (p.links ?? []) as string[]) { if (!by.has(t)) by.set(t, []); by.get(t)!.push(p); }
    backs.set(home.pages, by);
  }
  const marks = ['[[' + id + ']]', '[[' + id + '|', '[[' + id + '#'];
  return (by.get(id) ?? []).map((p) => ({
    p, line: lines[p.id] ?? String(p.body ?? '').split('\n').find((l) => marks.some((k) => l.includes(k)))?.replace(/^[\s>#*+-]+/, '').slice(0, 240) ?? '',
  }));
}

/** The topic a page's id gives for a "file this chat" prompt (`domain:` is the lobe id's own prefix). */
const topicRef = (lobeId: string) => lobeId.replace(/^domain:/, '');
export const filePrompt = (pageId: string, lobeId: string) => `File the chat [[${pageId}]] under the topic [[${topicRef(lobeId)}]] in Keepfold.`;

const u8 = (b64: string) => { const s = atob(b64), u = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i); return u; };
const near = new WeakMap<object, { ids: ArrayLike<number>; per: number } | null>();
function nearTable(m: Model) {
  const b = m.blob;
  if (!b) return null;
  if (near.has(b)) return near.get(b)!;
  let out: { ids: ArrayLike<number>; per: number } | null = null;
  try {
    const raw = (b as any).near?.ids, n = b.nodes.ids.length;
    if (typeof raw === 'string' && n) {
      const u = u8(raw);
      // the engine's own rule: 8 neighbours per page, as 32-bit ids when the table is that long, else 16-bit
      if (u.length >= n * 32) out = { ids: new Uint32Array(u.buffer, 0, Math.floor(u.length / 4)), per: 8 };
      else if (u.length >= n * 16) out = { ids: new Uint16Array(u.buffer, 0, Math.floor(u.length / 2)), per: 8 };
    }
  } catch { out = null; }
  near.set(b, out);
  return out;
}

/** What the brain's blob says of a page beyond its links: the pages near it in meaning, and (for a chat in the unsorted
 *  ring) the topics the brain would file it under. Both empty when the blob does not carry them. */
export function blobInfo(m: Model, id: string): { similar: string[]; beacons: string[] } {
  const b = m.blob, out = { similar: [] as string[], beacons: [] as string[] };
  if (!b) return out;
  const i = b.nodes.ids.indexOf(id);
  if (i < 0) return out;
  const t = nearTable(m), links = new Set(((m.pages.get(id)?.links ?? []) as string[]));
  if (t) {
    for (let k = 0; k < t.per; k++) {
      const j = t.ids[i * t.per + k], sid = j < b.nodes.ids.length && j !== i ? b.nodes.ids[j] : null;
      if (sid && !links.has(sid) && m.pages.has(sid)) out.similar.push(sid);
    }
  }
  const lobeIdx = lobeOf(b, i);
  if (b.lobes[lobeIdx]?.archive) {
    const bc = (b as any).beacons?.[String(i)];
    if (Array.isArray(bc)) for (const k of bc.slice(0, 3)) if (Number.isInteger(k) && b.lobes[k]) out.beacons.push(b.lobes[k].id);
  }
  return out;
}
const lobeTab = new WeakMap<object, Uint16Array>();
const lobeOf = (b: NonNullable<Model['blob']>, i: number) => {
  let t = lobeTab.get(b);
  if (!t) lobeTab.set(b, (t = decode(b.nodes.lobe, 'u16') as Uint16Array));
  return t[i];
};

/** Counts of concepts by state under one domain or area (the old dashboard script's groupCounts). */
export function groupCounts(home: Home, n: { id: string; kind: string }): Record<string, number> {
  const key = n.kind === 'domain' ? 'domain' : 'area', c: Record<string, number> = Object.fromEntries([...STATES, 'practiced'].map((s) => [s, 0]));
  for (const x of (home.graph?.nodes ?? []) as any[]) {
    const s = x.state === 'solid' && x.ai_only ? 'practiced' : x.state; // Solid counts checked concepts only
    if (x.kind === 'concept' && x[key] === n.id && s in c) c[s]++;
  }
  return c;
}

export const VERDICT: Record<string, [string, string]> = { correct: ['✓', t('correct')], partial: ['½', t('partial')], wrong: ['✗', t('wrong')] };
export { fmtDay, modelOf };
