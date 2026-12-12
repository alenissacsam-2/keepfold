import type { Home } from './store';

// The dashboard's tabs, in its order. Study is for students only: a personal or business edition
// (or a vault that studies nothing) has no Study tab and no Study panel.
export const ALL = ['home', 'brain', 'library', 'you', 'timeline', 'ideas', 'study', 'help'] as const;
export type Section = (typeof ALL)[number];
export const TITLES: Record<Section, string> = {
  home: 'Home', brain: 'Brain', library: 'Library', you: 'You', timeline: 'Timeline', ideas: 'Ideas', study: 'Study', help: 'Help',
};

export function sectionsFor(home: Home | null): Section[] {
  const personal = home && ['personal', 'business'].includes(String(home.edition));
  const studies = !home || (home.studies !== false && !personal);
  return ALL.filter((s) => studies || s !== 'study');
}
