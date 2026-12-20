import { t } from '../i18n';
import type { Home } from './store';

// The dashboard's places, in its order: Home, Brain and, for students only, Study. A personal or business edition (or a vault
// that studies nothing) has no Study panel. Library, You, Timeline, Ideas and Help are not places any more: an old link to one
// lands on Home, the Brain or the app (route.ts); their words stay here for the page bodies that still name them.
export const ALL = ['home', 'brain', 'study'] as const;
export type Section = (typeof ALL)[number];
export const TITLES: Record<string, string> = {
  home: t('Home'), brain: t('Brain'), study: t('Study'), library: t('Library'), you: t('You'), timeline: t('Timeline'), ideas: t('Ideas'), help: t('Help'),
};

export function sectionsFor(home: Home | null): Section[] {
  const personal = home && ['personal', 'business'].includes(String(home.edition));
  const studies = !home || (home.studies !== false && !personal);
  return ALL.filter((s) => studies || s !== 'study');
}
