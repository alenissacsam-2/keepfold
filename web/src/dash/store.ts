import { flash } from '../eyes';
import { toast } from '../feedback';
import { t } from '../i18n';
import { shownTitle } from '../titleText';
import { createStore } from '../store';
import { ApiError, dapi } from './api';
import { BLOB, LIVE } from './mode';
import { sameScene } from './brain/sameScene';

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Page = { id: string; title: string; kind: string; cluster?: string | null; summary?: string | null; body?: string; excerpt?: string; said?: string; tags?: string[]; props?: Record<string, any>; [k: string]: any };
/** One learning path of dashboard.paths; concepts are ids, joined with graph.nodes by study/paths.ts. */
export type PathRow = {
  id: string; kind: 'placement' | 'plan' | 'coursework'; title: string; summary?: string | null; status: string; deadline?: string | null; days_left?: number | null;
  phases: { id: string; title: string; status: string; started?: string | null; ended?: string | null; done: number; left: number; section?: string | null; next?: string | null; sheet?: { done: number; total: number; topics?: { topic: string; done: number; total: number }[] } | null }[];
  current?: { phase: string | null; section?: string | null; step?: string | null } | null;
  concepts: string[]; counts?: Partial<Record<'not_started' | 'unverified' | 'learning' | 'needs_refresh' | 'solid' | 'practiced', number>>; due?: number; last_day?: string | null;
  tests?: { id: string; title: string; company?: string | null; kind?: string; date?: string; days_left?: number | null; outcome?: string; readiness?: { solid: number; practiced?: number; total: number; share: number | null } }[];
  companies?: { company: string; stage?: string | null; applications: { id: string; title: string; stage?: string; stage_word?: string; why?: string | null }[]; tests: string[]; concepts: string[]; plans: string[]; closed: boolean; rounds?: { id: string; kind?: string; date?: string; days_left?: number | null; outcome?: string; status: 'upcoming' | 'waiting' | 'result'; note?: string | null }[]; asked?: string[]; last_note?: string | null }[];
  week?: { day: string; answers: number; minutes?: number }[]; streak?: number; minutes_week?: number;
  /** Coursework only (dashboard.paths): each course's credits, grade, attendance and marks, and the credit-weighted SGPA. */
  courses?: { id: string; title: string; credits: number | null; grade: string | number | null; points: number | null; attendance: { held: number; attended: number; share: number | null; can_miss: number; need: number } | null; marks: { id: string; title: string; score: number; max: number | null; share: number | null }[] }[];
  sgpa?: number | null;
  /** Placement only: the timed paper's sections with their minutes, and per section the last sittings (day, marks, seconds). */
  mock?: { sections: { id: string; minutes: number }[]; trend?: Record<string, { day: string; correct: number; total: number; seconds: number }[]> };
};
export type Home = {
  v?: unknown; as_of?: string; day?: string; owner?: { name?: string }; edition?: string; studies?: boolean;
  pages: Page[]; paths?: PathRow[]; clusters?: { id: string; title: string }[]; help?: { commands_md?: string; glossary_md?: string };
  [k: string]: any;
};
export type Update = { version: string; mode: string };
type Delta = { v?: unknown; full?: boolean; relock?: boolean; sections?: Record<string, any>; pages?: any; /* a delta: { upsert, removed, order } */ brain?: { blob: any } };

// The live data store: plain TS outside React; components read it with useSyncExternalStore
// (useStore). `home` is replaced, never mutated, by a delta, and nothing keys a component on it, so
// a delta re-renders in place: scroll and focus stay where they are.
export const dash = createStore({
  home: null as Home | null,
  stale: null as null | 'down' | 'key', // the header chip: the app is not answering, or refuses this page's key
  priv: false, // the Private switch (live): private items show
  switching: false,
  update: null as Update | null,
  indexing: null as { done: number; total: number } | null, // a big first embedding of the notes, from the poll
});

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const failed = (e: unknown) => dash.set({ stale: e instanceof ApiError && e.key ? 'key' : 'down' });
const KEY_TEXT = t('This page’s key expired. Open Keepfold from the tray or Start menu.');

// A flag, never data: this window has had its first home, so a later page load (Home again from Chat) is not "a minute after
// Keepfold starts". The notes themselves stay in memory only (private), so a new page still asks the app for them.
const WARM = 'keepfold.warm';
export const warmed = () => {
  try {
    return sessionStorage.getItem(WARM) === '1';
  } catch {
    return false; // storage off
  }
};

let V: unknown;
let privGen = 0; // bumped on every lock switch: an answer that raced one is dropped
let pollTimer = 0;
let polling = false;

// The server names the routine lobes in English (dashboard.GROUP_TITLES): worded here, once, as the home comes in.
const GROUP_WORD: Record<string, string> = {
  Journal: t('Journal'), 'About you': t('About you'), 'Study sessions': t('Study sessions'), 'Tests and applications': t('Tests and applications'), 'Study paths': t('Study paths'),
  'Projects, decisions and loops': t('Projects, decisions and loops'), People: t('People'), 'YouTube and NotebookLM': t('YouTube and NotebookLM'),
  'Unsorted chats': t('Unsorted chats'), Browsing: t('Browsing'), Unfiled: t('Unfiled'),
};
const word = (c: any) => ((c.kind === 'group' || c.kind === 'unfiled') && GROUP_WORD[c.title] ? { ...c, title: GROUP_WORD[c.title] } : c);
// A page's day title ("Journal 2026-12-22") reads "Journal, Tue 22 Dec" from here on: display only, the note keeps its title.
// A page list already drawn comes back as it is, so the search index and the backlinks (keyed by the list) survive a poll.
const drawn = new WeakSet<Page[]>();
function titled(pages: Page[] | undefined): Page[] | undefined {
  if (!pages || drawn.has(pages)) return pages;
  const out = pages.map((p) => { const title = shownTitle(p.title); return title === p.title ? p : { ...p, title }; });
  drawn.add(out);
  return out;
}
// The brain blob comes back as the same object while it is unchanged (and an already-worded one is left alone): the 3D stage is made for a blob, so a poll that
// only touched pages must not hand it a new one (brain/Stage3D.tsx).
const brains = new WeakMap<object, any>(), wordedBrains = new WeakSet<object>();
function brainOf(b: any) {
  if (wordedBrains.has(b)) return b;
  let w = brains.get(b);
  if (!w) { w = { ...b, lobes: b.lobes.map(word) }; wordedBrains.add(w); brains.set(b, w); }
  return w;
}
const worded = (h: Home): Home => ({ ...h, ...(h.pages ? { pages: titled(h.pages)! } : {}), ...(h.clusters ? { clusters: h.clusters.map(word) } : {}), ...(h.brain?.lobes ? { brain: brainOf(h.brain) } : {}) });

function merge(cur: Home, d: Delta): Home {
  if (d.full) {
    const { full: _f, relock: _r, ...rest } = d as any;
    return rest as Home;
  }
  const next: Home = { ...cur, ...d.sections };
  if (d.pages) {
    const by = new Map(cur.pages.map((p) => [p.id, p]));
    for (const p of d.pages.upsert as Page[]) by.set(p.id, p);
    for (const id of d.pages.removed as string[]) by.delete(id);
    next.pages = (d.pages.order as string[]).map((id) => by.get(id)).filter((p): p is Page => !!p);
  }
  if (d.brain) next.brain = sameScene(cur.brain, d.brain.blob) ? cur.brain : d.brain.blob; // an unchanged blob keeps its identity: the 3D stage is not made again
  return next;
}

/** The whole home or a delta, applied in place; the eyes wake. */
function applyDelta(d: Delta) {
  const cur = dash.get().home;
  if (!cur) return;
  V = d.v;
  dash.set({ home: worded(merge(cur, d)) });
  flash('wake', 700);
}

/** Ask for the next data load now (a write on Home shows at once, as the 3 s poll would). */
export const pollNow = () => poll();
async function poll() {
  clearTimeout(pollTimer);
  if (polling || document.hidden) return; // hidden: no timer; showing the tab polls at once
  polling = true;
  let d: Delta | null = null;
  const gen = privGen;
  try {
    const ver = await dapi('/api/home/version');
    // the switch relocked (30 minutes unused, Windows locked): the public home whole, no private item kept
    if (dash.get().priv && !ver.private) d = { ...(await dapi('/api/home')), full: true, relock: true };
    else if (ver.v !== V) d = await dapi('/api/home/delta?since=' + encodeURIComponent(String(V)) + (dash.get().priv ? '&private=1' : ''));
    dash.set({ update: ver.update || null, indexing: ver.indexing || null, stale: null });
  } catch (e) {
    failed(e);
  }
  polling = false;
  pollTimer = window.setTimeout(poll, 3000);
  if (!d || gen !== privGen || dash.get().switching) return; // the switch moved meanwhile: its own load wins
  if (d.relock && dash.get().priv) {
    privGen++;
    dash.set({ priv: false });
  }
  if (d.full || d.v !== V) applyDelta(d);
}

let first: Promise<void> | null = null;
/** Live: GET /api/home until it answers (a failure waits 3 s and asks again). Snapshot: fill from the blob. Asked once: dash.tsx starts it before the first paint,
 *  boot() joins it. */
export function loadFirst(): Promise<void> {
  first ??= (async () => {
    if (!LIVE) {
      const home = JSON.parse(BLOB!.textContent || '{}') as Home;
      V = home.v;
      dash.set({ home: worded(home) });
      return;
    }
    for (;;) {
      try {
        const home = await dapi<Home>('/api/home');
        V = home.v;
        dash.set({ home: worded(home), stale: null });
        try {
          sessionStorage.setItem(WARM, '1');
        } catch {
          /* storage off */
        }
        return;
      } catch (e) {
        failed(e);
      }
      await sleep(3000);
    }
  })();
  return first;
}

/** Live: the first home, then poll every 3 s. Snapshot: nothing but the blob, no fetch, no polling, no timer. */
let booted = false;
export async function boot() {
  if (booted) return; // the live document asks when the dashboard group first shows
  booted = true;
  await loadFirst();
  if (!LIVE) return;
  document.addEventListener('visibilitychange', () => !document.hidden && void poll());
  pollTimer = window.setTimeout(poll, 3000);
}

/** The Private switch: unlock asks Windows Hello (the server); then the whole home again, not a delta. */
export async function setPrivate(on: boolean) {
  if (dash.get().switching) return;
  dash.set({ switching: true });
  try {
    const r = await dapi<{ unlocked?: boolean; message?: string }>(on ? '/api/home/unlock' : '/api/home/lock', {});
    if (on && !r.unlocked) {
      toast.error(r.message || t('Private items stay hidden.'));
      return;
    }
    const d = await dapi<Home & { relock?: boolean }>(on ? '/api/home?private=1' : '/api/home');
    privGen++;
    dash.set({ priv: on && !d.relock });
    applyDelta({ ...d, full: true });
  } catch (e) {
    toast.error(e instanceof ApiError && e.key ? KEY_TEXT : t('Keepfold is not answering.'));
  } finally {
    dash.set({ switching: false });
  }
}

/** Restart to update (installer mode): the app applies the prepared update. */
export async function applyUpdate() {
  try {
    await dapi('/api/update/apply', {});
    toast(t('Keepfold is closing to install the update. It reopens by itself when it is done.'));
  } catch (e) {
    toast.error((e as Error).message);
  }
}
