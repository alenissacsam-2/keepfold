import { useEffect } from 'react';
import { createStore, useStore } from '../store';
import { ALL, sectionsFor, type Section } from './sections';
import { LIVE } from './mode';
import { dash } from './store';

// Sections, as the old dashboard script's show(): replaceState (never pushState); hashchange shows the section;
// boot reads the hash, else Home; the page scrolls to the top on a change.
// Old addresses: Library is now the Brain's list, Ideas a card on Home; You, Timeline and Help moved to the app (only the live
// page can follow them: a snapshot has no app, so it opens Home).
const MOVED: Record<string, string> = { library: 'brain', ideas: 'home' };
const OTHER: Record<string, string> = { you: '/manage#settings/about', timeline: '/manage#tonight', help: '/manage#settings' };

/** Where a hash goes: a section of this page, or (live) another page of the app. */
function resolve(h: string): Section {
  const name = MOVED[h] ?? h;
  if (LIVE && OTHER[h]) location.replace(OTHER[h]);
  return (ALL as readonly string[]).includes(name) ? (name as Section) : 'home';
}
export const route = createStore({ current: resolve(location.hash.slice(1)) });

export function show(name: string) {
  const list = sectionsFor(dash.get().home);
  const target = resolve(name);
  const next = list.includes(target) ? target : 'home';
  const changed = next !== route.get().current;
  if (changed) route.set({ current: next });
  try {
    if (location.hash !== '#' + next) history.replaceState(null, '', '#' + next); // an old name is rewritten even on the place it lands on
  } catch {
    /* a file URL may refuse */
  }
  if (changed) window.scrollTo(0, 0);
}

export const useSections = (): Section[] => sectionsFor(useStore(dash).home);

/** hashchange shows the section; a hash for a tab this edition lacks (Study) falls back to Home. */
export function useRoute(sections: Section[]) {
  const cur = useStore(route).current;
  useEffect(() => {
    const f = () => show(location.hash.slice(1));
    addEventListener('hashchange', f);
    return () => removeEventListener('hashchange', f);
  }, []);
  useEffect(() => {
    if (!sections.includes(cur)) show('home');
  }, [sections, cur]);
  return cur;
}
