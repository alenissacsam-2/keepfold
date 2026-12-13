import { Tabs } from '@base-ui/react/tabs';
import { TITLES, type Section } from './sections';

// The ink rail (900 px and up): one drawer front per section, in sections.ts's order. It is the page's tab list: the label is the
// tab's name, the pull is decoration, the pulled-out drawer is the selected tab. Arrow keys move through it up and down.
export default function Rail({ sections }: { sections: Section[] }) {
  return (
    <div className="drail-col">
      <Tabs.List className="drail" aria-label="Sections" activateOnFocus>
        {sections.map((s) => (
          <Tabs.Tab key={s} value={s} id={`tab-${s}`} aria-controls={`view-${s}`} className="dtab dc-drawer">
            <span className="dc-holder"><span className="dc-holder-label">{TITLES[s]}</span></span>
            <span className="dc-pull" aria-hidden="true" />
          </Tabs.Tab>
        ))}
      </Tabs.List>
    </div>
  );
}
