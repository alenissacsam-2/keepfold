import { Tabs } from '@base-ui/react/tabs';
import { useStore } from '../store';
import { t } from '../i18n';
import { TITLES, type Section } from './sections';
import { dash } from './store';

// The count beside a drawer's name (CSS generated content, so the tab's name stays its title), only where the data has one: pages in the Library, topics in the Brain, open ideas in Ideas.
const len = (v: unknown) => (Array.isArray(v) ? v.length : 0);
function useCounts(): Partial<Record<Section, number>> {
  const { home } = useStore(dash);
  if (!home) return {};
  const lobes = (home.clusters ?? []).filter((c) => ((c as { count?: number }).count ?? 0) > 0).length;
  return { library: home.pages.length, brain: lobes, ideas: len(home.loops) + len(home.follow_ups) + len(home.resurface) };
}

// The ink rail (900 px and up): one drawer front per section, in sections.ts's order. It is the page's tab list: the label is the
// tab's name, the pull is decoration, the pulled-out drawer is the selected tab. Arrow keys move through it up and down.
export default function Rail({ sections }: { sections: Section[] }) {
  const n = useCounts();
  return (
    <div className="drail-col">
      <Tabs.List className="drail" aria-label={t('Sections')} activateOnFocus>
        {sections.map((s) => (
          <Tabs.Tab key={s} value={s} id={`tab-${s}`} aria-controls={`view-${s}`} className="dtab dc-drawer">
            <span className="dc-line" data-n={n[s] || undefined}>
              <span className="dc-holder"><span className="dc-holder-label">{TITLES[s]}</span></span>
            </span>
            <span className="dc-pull" aria-hidden="true" />
          </Tabs.Tab>
        ))}
      </Tabs.List>
    </div>
  );
}
