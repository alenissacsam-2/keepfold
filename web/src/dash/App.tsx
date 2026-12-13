import { Tabs } from '@base-ui/react/tabs';
import { Tooltip } from '@base-ui/react/tooltip';
import { useCallback, useEffect, useRef } from 'react';
import { Announcer, ToastHost, ToastProvider } from '../feedback';
import { useMedia } from '../hooks';
import { useStore } from '../store';
import Header from './Header';
import Palette from './Palette';
import { installKeys } from './keys';
import { useLayer } from './layers';
import { LIVE } from './mode';
import { show, useRoute, useSections } from './route';
import { TITLES, type Section } from './sections';
import { boot, dash, openPage } from './store';
import Brain from './brain/Brain';
import Help from './home/Help';
import Home from './home/Home';
import Ideas from './ideas/Ideas';
import Study from './study/Study';
import Timeline from './timeline/Timeline';
import You from './you/You';

// One panel per section, kept in the DOM (hidden unless current) so a section's own state is never
// thrown away by a tab change. D1 (Home, Help) to D5 fill them; until then each shows its title and says so.
function Panel({ id, current, tabs }: { id: Section; current: boolean; tabs: boolean }) {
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
      {id === 'home' ? <Home /> : id === 'brain' ? <Brain /> : id === 'help' ? <Help /> : id === 'you' ? <You /> : id === 'timeline' ? <Timeline /> : id === 'ideas' ? <Ideas /> : id === 'study' ? <Study /> : (
        <p className="dnote">
          Not moved yet.
          {LIVE && <> <a href="/">Open it in the current dashboard</a></>}
        </p>
      )}
    </section>
  );
}

export default function DashApp() {
  const { home, reader } = useStore(dash);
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
  // the reader is D1's; its id and its place on the Esc stack are D0's, so Esc order can be tested
  const closeReader = useCallback(() => openPage(null), []);
  useLayer(reader != null, closeReader);
  useEffect(() => {
    if (reader != null) document.body.dataset.reader = reader;
    else delete document.body.dataset.reader;
  }, [reader]);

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
        </Tabs.Root>
        <Palette sections={sections} />
        <ToastHost />
      </ToastProvider>
    </Tooltip.Provider>
  );
}
