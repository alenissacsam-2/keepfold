import { useEffect } from 'react';
import { createStore, useStore } from '../store';
import { ALL, sectionsFor, type Section } from './sections';
import { dash } from './store';

// Sections, as the old dashboard script's show(): replaceState (never pushState); hashchange shows the section;
// boot reads the hash, else Home; the page scrolls to the top on a change.
const fromHash = (): Section => {
  const h = location.hash.slice(1);
  return (ALL as readonly string[]).includes(h) ? (h as Section) : 'home';
};
export const route = createStore({ current: fromHash() });

export function show(name: string) {
  const list = sectionsFor(dash.get().home);
  const next = (list as readonly string[]).includes(name) ? (name as Section) : 'home';
  if (next === route.get().current) return;
  route.set({ current: next });
  try {
    history.replaceState(null, '', '#' + next);
  } catch {
    /* a file URL may refuse */
  }
  window.scrollTo(0, 0);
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
