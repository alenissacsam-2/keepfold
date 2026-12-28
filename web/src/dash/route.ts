import { useEffect } from 'react';
import { createStore, useStore } from '../store';
import { ALL, sectionsFor, type Section } from './sections';
import { dash } from './store';
import { groupOf, where } from '../shell/nav';
import { arrive, leave, leaveGroup, own } from '../shell/scroll';

// Sections, as the old dashboard script's show(): replaceState (never pushState); hashchange shows the section;
// boot reads the hash, else Home; the page scrolls to the top on a change. Study alone has a sub-address, #study/<path id>:
// `sub` is that id (decoded), null on every other address.
// Old addresses: Library is now the Brain's list, Ideas a card on Home; You, Timeline and Help are pages of the app group (aliases in ../sections.ts;
// a snapshot has no app, so it opens Home).
const MOVED: Record<string, string> = { library: 'brain', ideas: 'home' };

/** Where a hash goes: a section of this group, or Home. */
function resolve(h: string): Section {
  const name = MOVED[h] ?? h;
  return (ALL as readonly string[]).includes(name) ? (name as Section) : 'home';
}

/** A hash split into its section, the text after the slash and, for Study, that text decoded as a path id. */
function split(hash: string): { head: string; rest: string; sub: string | null } {
  const [head, ...tail] = hash.split('/'), rest = tail.join('/');
  let sub: string | null = null;
  try {
    sub = head === 'study' && rest ? decodeURIComponent(rest) : null;
  } catch {
    /* a bad escape: the overview */
  }
  return { head, rest, sub };
}
const first = split(location.hash.slice(1));
export const route = createStore({ current: resolve(first.head), sub: first.sub });
own('dash', () => `${route.get().current}/${route.get().sub ?? ''}`);

export function show(name: string) {
  const list = sectionsFor(dash.get().home);
  const { head, rest, sub } = split(name);
  const target = resolve(head);
  const next = list.includes(target) ? target : 'home';
  const keep = next === 'study' && head === 'study' ? sub : null;
  const cur = route.get();
  const crossing = where.get().g !== 'dash'; // from the app group: its page's scroll is saved under the app's name
  const changed = next !== cur.current || keep !== cur.sub;
  if (crossing) leaveGroup(where.get().g);
  if (changed) {
    if (!crossing) leave(`${cur.current}/${cur.sub ?? ''}`); // where this place was scrolled to, for a way back (shell/scroll.ts)
    route.set({ current: next, sub: keep });
  }
  if (crossing) where.set({ g: 'dash' });
  const hash = '#' + next + (keep != null ? '/' + rest : '');
  try {
    if (location.hash !== hash) history[crossing ? 'pushState' : 'replaceState'](null, '', hash); // an old name is rewritten even on the place it lands on; a crossing from the app is one Back step
  } catch {
    /* a file URL may refuse */
  }
  if (changed || crossing) arrive(`${next}/${keep ?? ''}`); // the top, or where this place was left on a way back
}

export const useSections = (): Section[] => sectionsFor(useStore(dash).home);

/** The page is drawn only after its first data (firstpaint.ts, up to 700 ms), and `route` read the address when this file loaded: a hashchange in between
 *  (a link or a script that moved the hash in that window) had no listener yet. Called once on mount: show the place the address names now. */
function catchUp() {
  const h = location.hash.slice(1);
  if (!h || h.startsWith('read=') || groupOf(location.hash) !== 'dash') return; // #read= is the reader's link (useDash); the app's hashes are its router's
  const { head, sub } = split(h), cur = route.get();
  if (resolve(head) !== cur.current || (head === 'study' && sub !== cur.sub)) show(h);
}

/** hashchange shows the section; a hash for a tab this edition lacks (Study) falls back to Home. */
export function useRoute(sections: Section[]) {
  const cur = useStore(route).current;
  useEffect(() => {
    const f = () => { if (groupOf(location.hash) === 'dash' && !location.hash.startsWith('#read=')) show(location.hash.slice(1)); }; // the app's hashes are its router's, #read= is the reader's (useDash)
    addEventListener('hashchange', f);
    catchUp();
    return () => removeEventListener('hashchange', f);
  }, []);
  const mine = useStore(where).g === 'dash';
  useEffect(() => {
    if (mine && !sections.includes(cur)) show('home'); // a tab this edition lacks; never while the app group is on screen
  }, [sections, cur, mine]);
  return cur;
}
