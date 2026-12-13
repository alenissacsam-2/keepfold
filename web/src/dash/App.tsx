import { Tabs } from '@base-ui/react/tabs';
import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect, useRef, type ComponentType } from 'react';
import { Announcer, ToastHost, ToastProvider } from '../feedback';
import { useMedia } from '../hooks';
import { useStore } from '../store';
import Header from './Header';
import Palette from './Palette';
import { installKeys } from './keys';
import { show, useRoute, useSections } from './route';
import { TITLES, type Section } from './sections';
import { boot, dash } from './store';
import Brain from './brain/Brain';
import Help from './home/Help';
import Home from './home/Home';
import Ideas from './ideas/Ideas';
import Library from './library/Library';
import Reader from './reader/Reader';
import Study from './study/Study';
import Timeline from './timeline/Timeline';
import You from './you/You';

// One screen per section: a full record over the section ids, so a tab with no screen is a type error.
const SCREEN: Record<Section, ComponentType> = {
  home: Home, brain: Brain, library: Library, you: You, timeline: Timeline, ideas: Ideas, study: Study, help: Help,
};

// One panel per section, kept in the DOM (hidden unless current) so a section's own state is never
// thrown away by a tab change.
function Panel({ id, current, tabs }: { id: Section; current: boolean; tabs: boolean }) {
  const Screen = SCREEN[id];
  return (
    <section
      id={`view-${id}`}
      className="dpanel"
      role={tabs ? 'tabpanel' : undefined}
      aria-labelledby={tabs ? `tab-${id}` : `h-${id}`}
      tabIndex={tabs ? -1 : undefined}
      hidden={!current}
    >
      <h1 id={`h-${id}`} tabIndex={-1}>{id === 'you' ? dash.get().home?.owner?.name || TITLES[id] : id === 'ideas' ? 'Ideas and loops' : TITLES[id]}</h1>
      <Screen />
    </section>
  );
}

export default function DashApp() {
  const { home } = useStore(dash);
  const sections = useSections();
  const cur = useRoute(sections);
  const list = useRef(sections);
  list.current = sections;
  const narrow = useMedia('(max-width: 759.98px)');
  const tabs = !!home && !narrow;
  useEffect(() => {
    void boot();
    return installKeys(() => list.current);
  }, []);
  return (
    <Tooltip.Provider>
      <ToastProvider>
        <a
          className="skip"
          href="#main"
          onClick={(e) => {
            e.preventDefault();
            const h1 = document.querySelector<HTMLElement>(`#view-${cur} h1`);
            h1?.focus();
            h1?.scrollIntoView({ block: 'start' });
          }}
        >
          Skip to the section
        </a>
        <Tabs.Root value={cur} onValueChange={(v) => show(String(v))} className="dash col">
          <Header sections={sections} current={cur} />
          <main id="main">
            {home && sections.map((s) => <Panel key={s} id={s} current={s === cur} tabs={tabs} />)}
            <Announcer />
          </main>
          <Reader />
        </Tabs.Root>
        <Palette sections={sections} />
        <ToastHost />
      </ToastProvider>
    </Tooltip.Provider>
  );
}
