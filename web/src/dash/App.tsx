import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect, type ComponentType } from 'react';
import Mascot from '../Mascot';
import { Announcer, ToastHost, ToastProvider } from '../feedback';
import { useEyes } from '../eyes';
import { t } from '../i18n';
import { useStore } from '../store';
import { Pill } from '../kit';
import Dock from '../shell/Dock';
import PageHead from '../shell/PageHead';
import Shell from '../shell/Shell';
import { greeting } from '../shell/phase';
import { Lock } from 'lucide-react';
import Notices, { PrivateToggle } from './Notices';
import Palette from './Palette';
import { dapi } from './api';
import { installKeys } from './keys';
import { openPalette } from './layers';
import { LIVE } from './mode';
import { route, show, useRoute, useSections } from './route';
import { TITLES, type Section } from './sections';
import { needs } from './needs';
import { boot, dash } from './store';
import Brain from './brain/Brain';
import Home from './home/Home';
import { readerBus } from './reader/bus';
import Reader from './reader/Reader';
import Study, { StudyDock, StudyHead } from './study/Study';

// One screen per place: a full record over the section ids, so a place with no screen is a type error.
const SCREEN: Record<Section, ComponentType> = { home: Home, brain: Brain, study: Study };

// The Home mascot stands in the page head: the live eyes (wake, saving, recall, sleep) at the size the head gives it.
const HomeMascot = ({ size }: { size: number }) => <Mascot state={useEyes()} size={size} />;

// Keeps a thought through the app's capture route (the dock's plus and Ctrl Enter, the phone's + sheet).
const capture = (text: string) => dapi('/api/capture', { text }).then(() => undefined);
// Until Home is rebuilt on the dock, Enter hands the question to Home's quick chat box (it fills and focuses it; nothing is sent).
const ask = (text: string) => { document.dispatchEvent(new CustomEvent('kf:quick-chat-fill', { detail: text })); };

// One panel per place, kept in the DOM (hidden unless current) so a place's own state is never thrown away by a change of place.
function Panel({ id, current }: { id: Section; current: boolean }) {
  const Screen = SCREEN[id];
  const home = useStore(dash).home;
  const isHome = id === 'home';
  return (
    <section id={`view-${id}`} className="dpanel" aria-labelledby={`h-${id}`} hidden={!current}>
      {id === 'study' ? <StudyHead /> : <PageHead
        id={`h-${id}`}
        title={isHome ? greeting(home?.owner?.name ?? '') : TITLES[id]}
        date={isHome}
        pill={<><PrivateToggle /><Pill icon={Lock}>{t('Kept on this computer')}</Pill></>}
        mascot={isHome ? (s) => <HomeMascot size={s} /> : undefined}
      />}
      <div className="dash"><Screen /></div>
    </section>
  );
}

// Before the first data: shapes laid out like a page (a title, three tiles), never a lone spinner. Decoration only.
const Skeleton = () => (
  <div className="ks-skel" aria-hidden="true">
    <span className="ks-skel-h" />
    <div className="ks-skel-row"><span /><span /><span /></div>
  </div>
);

export default function DashApp() {
  const { home } = useStore(dash);
  const sections = useSections();
  const waiting = useStore(needs).n;
  const cur = useRoute(sections);
  const list = sections;
  useEffect(() => {
    void boot();
  }, []);
  useEffect(() => installKeys(() => list), [list]);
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
  const edition = home && (['personal', 'business'].includes(String(home.edition)) || home.studies === false) ? 'memory' : 'student';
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
        <Shell
          here="dash"
          edition={edition}
          current={cur}
          onNavigate={(id) => show(id)}
          onSearch={openPalette}
          live={LIVE}
          review={waiting}
          busy={!home}
          notice={<Notices />}
          capture={LIVE ? capture : undefined}
          dock={LIVE && home && cur === 'home' ? <Dock placeholder={t('Ask or keep anything')} hint={t('Enter asks · Ctrl Enter keeps')} onAsk={ask} onKeep={capture} /> : LIVE && home && cur === 'study' ? <StudyDock onKeep={capture} /> : undefined}
          after={<Announcer />}
        >
          {!home && <Skeleton />}
          {home && <div id="dash" data-pages={home.pages.length}>{sections.map((s) => <Panel key={s} id={s} current={s === cur} />)}</div>}
        </Shell>
        <Reader />
        <Palette sections={sections} />
        <ToastHost />
      </ToastProvider>
    </Tooltip.Provider>
  );
}
