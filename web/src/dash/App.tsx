import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect, useLayoutEffect, useMemo, type ComponentType } from 'react';
import Mascot from '../Mascot';
import { Announcer, ToastHost, ToastProvider } from '../feedback';
import { flash, useEyes } from '../eyes';
import { t } from '../i18n';
import { Bone, Handoff } from '../kit';
import { enterPage } from '../pageEntry';
import { useStore } from '../store';
import PageHead from '../shell/PageHead';
import Shell from '../shell/Shell';
import type { Edition } from '../shell/nav';
import { greeting } from '../shell/phase';
import { TIP_TIMING } from '../Tip';
import Notices, { PrivateToggle, UpdateChip } from './Notices';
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
import HomeDock from './home/HomeDock';
import Lead from './home/Lead';
import { readerBus } from './reader/bus';
import Reader from './reader/Reader';
import Study, { StudyDock, StudyHead } from './study/Study';

// One screen per place: a full record over the section ids, so a place with no screen is a type error.
const SCREEN: Record<Section, ComponentType> = { home: Home, brain: Brain, study: Study };

// The Home mascot stands in the page head: the live eyes (wake, saving, recall, sleep) at the size the head gives it.
const HomeMascot = ({ size }: { size: number }) => {
  useEffect(() => { const wake = () => flash('wake', 700); window.addEventListener('focus', wake); return () => window.removeEventListener('focus', wake); }, []); // it wakes when the window comes to the front
  return <Mascot state={useEyes()} size={size} />;
};

// Keeps a thought through the app's capture route (the dock's plus and Ctrl Enter, the phone's + sheet).
const capture = (text: string) => dapi('/api/capture', { text }).then(() => undefined);

// One panel per place, kept in the DOM (hidden unless current) so a place's own state is never thrown away by a change of place.
function Panel({ id, current }: { id: Section; current: boolean }) {
  const Screen = SCREEN[id];
  const home = useStore(dash).home;
  const isHome = id === 'home';
  return (
    <section id={`view-${id}`} className="dpanel" aria-labelledby={`h-${id}`} hidden={!current}>
      {id === 'brain' ? null : id === 'study' ? <StudyHead /> : <PageHead
        id={`h-${id}`}
        title={isHome ? greeting(home?.owner?.name ?? '') : TITLES[id]}
        lead={isHome ? <Lead /> : undefined}
        date={isHome}
        lock={<PrivateToggle />}
        mascot={isHome ? (s) => <HomeMascot size={s} /> : undefined}
      />}
      <div className="dash"><Screen /></div>
    </section>
  );
}

// Before the first data: shapes laid out like Home (the greeting, two rows of tiles), never a lone spinner. Decoration only; Handoff shows it after 300 ms.
const TILE = 'calc(24px * var(--brm))';
const Skeleton = () => (
  <div className="ks-skel" aria-hidden="true">
    <Bone w="min(360px, 70%)" h={44} r={16} />
    <Bone w="min(260px, 50%)" h={16} />
    <div className="ks-skel-row"><Bone h={172} r={TILE} /><Bone h={172} r={TILE} /><Bone h={172} r={TILE} /></div>
    <div className="ks-skel-row" data-wide=""><Bone h={140} r={TILE} /><Bone h={140} r={TILE} /></div>
  </div>
);

const FIRST_EDITION: Edition = 'student'; // until the first home says otherwise

/** The dashboard group's hooks and pieces, for whichever root draws them: the live document (App.tsx, one Shell for both groups) or the snapshot (DashApp below).
 *  `active` is whether the group is on screen: its data loads, its keys and the #read= link work only then, and the panels stay mounted (hidden) either way. */
export function useDash(active: boolean) {
  const { home } = useStore(dash);
  const sections = useSections();
  const waiting = useStore(needs).n;
  const cur = useRoute(sections);
  useEffect(() => {
    if (active) void boot(); // once: boot() ignores a second call
  }, [active]);
  useLayoutEffect(() => { // before the first paint, so a tile that is to rise is never seen at rest first
    if (active) enterPage('dash:' + cur);
  }, [active, cur]);
  useEffect(() => (active ? installKeys(() => sections) : undefined), [sections, active]);
  // the desktop's quick capture box opens a hit as /?t=…#read=<id> (G31), a page just loaded or a window already open (it sets the hash, no reload): the reader opens once the pages are in
  const loaded = !!home;
  useEffect(() => {
    if (!active || !loaded) return;
    const open = () => {
      const m = /^#read=(.+)$/.exec(location.hash);
      if (!m) return;
      try {
        readerBus.open(decodeURIComponent(m[1]));
      } catch {
        /* a bad escape: no page */
      }
      history.replaceState(null, '', '#' + route.get().current);
    };
    open();
    window.addEventListener('hashchange', open);
    return () => window.removeEventListener('hashchange', open);
  }, [loaded, active]);
  // the same element until the places, the current one or the page count change: a change of group re-renders the root, and React skips this whole subtree
  const count = home?.pages.length, places = sections.join();
  const body = useMemo(() => (
    <Handoff ready={loaded} skeleton={<Skeleton />}>
      {loaded && <div id="dash" data-pages={count}>{places.split(',').map((s) => <Panel key={s} id={s as Section} current={s === cur} />)}</div>}
    </Handoff>
  ), [loaded, count, places, cur]);
  const edition: Edition | null = home ? ((['personal', 'business'].includes(String(home.edition)) || home.studies === false) ? 'memory' : 'student') : null;
  return {
    edition,
    current: cur,
    review: waiting,
    busy: !home,
    notice: <Notices />,
    headExtra: <UpdateChip />,
    sheetExtra: <PrivateToggle />,
    dock: LIVE && home && cur === 'home' ? <HomeDock /> : LIVE && home && cur === 'study' ? <StudyDock onKeep={capture} /> : undefined,
    body,
    overlays: <><Reader /><Palette sections={sections} /></>,
  };
}

/** The snapshot's root: the dashboard group alone, in its own Shell (dash.tsx). */
export default function DashApp() {
  const d = useDash(true);
  return (
    <Tooltip.Provider {...TIP_TIMING}>
      <ToastProvider>
        <a
          className="skip"
          href="#main"
          onClick={(e) => {
            e.preventDefault();
            const h1 = document.querySelector<HTMLElement>(`#view-${d.current} h1`);
            h1?.focus();
            h1?.scrollIntoView({ block: 'start' });
          }}
        >
          {t('Skip to the section')}
        </a>
        <Shell
          here="dash"
          edition={d.edition ?? FIRST_EDITION}
          current={d.current}
          onNavigate={(id) => show(id)}
          onSearch={openPalette}
          live={LIVE}
          review={d.review}
          busy={d.busy}
          notice={d.notice}
          headExtra={d.headExtra}
          sheetExtra={d.sheetExtra}
          capture={LIVE ? capture : undefined}
          dock={d.dock}
          after={<Announcer />}
        >
          {d.body}
        </Shell>
        {d.overlays}
        <ToastHost />
      </ToastProvider>
    </Tooltip.Provider>
  );
}
