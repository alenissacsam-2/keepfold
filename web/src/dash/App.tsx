import { Tabs } from '@base-ui/react/tabs';
import { Search } from 'lucide-react';
import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect, useRef, type ComponentType } from 'react';
import { Announcer, ToastHost, ToastProvider } from '../feedback';
import { useMedia } from '../hooks';
import { t } from '../i18n';
import { useStore } from '../store';
import Header from './Header';
import Palette from './Palette';
import Rail from './Rail';
import TabBar from './TabBar';
import { installKeys } from './keys';
import { openPalette } from './layers';
import { route, show, useRoute, useSections } from './route';
import { TITLES, type Section } from './sections';
import { boot, dash } from './store';
import Brain from './brain/Brain';
import Help from './home/Help';
import Home from './home/Home';
import Ideas from './ideas/Ideas';
import Library from './library/Library';
import { readerBus } from './reader/bus';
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
      <div className="dhead">
        <h1 id={`h-${id}`} tabIndex={-1}>{id === 'you' ? dash.get().home?.owner?.name || TITLES[id] : id === 'ideas' ? t('Ideas and loops') : TITLES[id]}</h1>
        {id !== 'help' && <button type="button" className="dsearch" aria-haspopup="dialog" aria-keyshortcuts="Control+K" onClick={openPalette}><Search size={18} strokeWidth={1.75} aria-hidden="true" />{t('Search the catalogue')}</button>}
      </div>
      <Screen />
    </section>
  );
}

// Skeleton pattern: shadcn/ui Skeleton (https://ui.shadcn.com/docs/components/skeleton), re-done as static CSS with an opacity pulse that
// reduced motion turns off. Magic UI number-ticker (https://magicui.design/docs/components/number-ticker) was considered for the counts and
// not used: the counts carry no event and the tests read them at once.
// Before the first data: shapes laid out like Home (the rail's drawers, a title, a slip, a card), never a lone spinner. Decoration only.
const SkelRail = () => <div className="drail-col" aria-hidden="true"><div className="drail">{Array.from({ length: 8 }, (_, i) => <span key={i} className="dskel-drawer" />)}</div></div>;
function Skeleton() {
  return (
      <div className="dskel" aria-hidden="true">
        <span className="dskel-h" />
        <div className="dskel-grid">
          <div className="dskel-slip">{Array.from({ length: 4 }, (_, i) => <span key={i} className="dskel-row" />)}</div>
          <div className="dskel-card"><span className="dskel-row" /><span className="dskel-block" /></div>
        </div>
      </div>
  );
}

export default function DashApp() {
  const { home } = useStore(dash);
  const sections = useSections();
  const cur = useRoute(sections);
  const list = useRef(sections);
  list.current = sections;
  const narrow = useMedia('(max-width: 899.98px)');
  const tabs = !!home && !narrow;
  useEffect(() => {
    void boot();
    return installKeys(() => list.current);
  }, []);
  // the desktop's quick capture box opens a hit as /?t=…#read=<id> (G31): the reader opens once the pages are in
  const loaded = !!home;
  useEffect(() => {
    const m = loaded && /^#read=(.+)$/.exec(location.hash);
    if (!m) return;
    try {
      readerBus.open(decodeURIComponent(m[1]));
    } catch {
      /* a bad escape: no page */
    }
    history.replaceState(null, '', '#' + route.get().current);
  }, [loaded]);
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
          {t('Skip to the section')}
        </a>
        <Tabs.Root value={cur} onValueChange={(v) => show(String(v))} orientation="vertical" className="dash col">
          <Header />
          <div className="dbody">
            {!home && !narrow && <SkelRail />}
            {tabs && <Rail sections={sections} />}
            <main id="main" aria-busy={!home}>
              {!home && <Skeleton />}
              {home && sections.map((s) => <Panel key={s} id={s} current={s === cur} tabs={tabs} />)}
              <Announcer />
            </main>
          </div>
          {home && narrow && <TabBar sections={sections} current={cur} />}
          <Reader />
        </Tabs.Root>
        <Palette sections={sections} />
        <ToastHost />
      </ToastProvider>
    </Tooltip.Provider>
  );
}
