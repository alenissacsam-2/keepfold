import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect, useLayoutEffect } from 'react';
import JobLine from './JobLine';
import AppPrivateLock from './AppPrivateLock';
import LocalBadge, { LivePill } from './LocalBadge';
import Section from './Section';
import SettingsIndex from './SettingsIndex';
import SpaceSlot from './SpaceSlot';
import './ShellStory';
import { asksTick, egress, receiptsTick, reviewCount, setEdition } from './actions';
import { api, embedded, hooks } from './api';
import { app, setSpaces } from './state';
import AppPalette from './AppPalette';
import EgressDialog, { openEgress } from './EgressDialog';
import GoneBanner from './GoneBanner';
import WelcomeDialog from './setup/welcome';
import { Announcer, ConfirmHost, ToastHost, ToastProvider } from './feedback';
import { flash } from './eyes';
import { t } from './i18n';
import { poll } from './job';
import { loadSection } from './lifecycle';
import Reconnecting from './Reconnecting';
import { openPalette } from './palette';
import { boot, route, show } from './route';
import { useDash } from './dash/App';
import { openPalette as openDashPalette } from './dash/layers';
import { show as showDash } from './dash/route';
import { META, SETTINGS, isSub, placeOf } from './sections';
import { useStore } from './store';
import BackLink from './shell/BackLink';
import { TIP_TIMING } from './Tip';
import { arrive } from './shell/scroll';
import PageHead from './shell/PageHead';
import { ITEMS, where, type NavId } from './shell/nav';
import { PillContext } from './shell/search';
import Shell from './shell/Shell';
import { enterPage } from './pageEntry';

// Keeps a thought through the app's own capture route (the phone's + opens the sheet that calls this).
const capture = (text: string) => api('/api/capture', { text }).then(() => undefined);

/** Start the app: boot, the first look, the polling while the page shows, and the way back after the app was gone. */
function useBoot() {
  useEffect(() => {
    const wantEgress = location.hash === '#egress'; // read before boot, which rewrites an unknown hash
    const off = boot();
    if (embedded()) return off; // the snapshot has no server: nothing is asked
    // what the first look asks; again when the app answers after being gone (api.ts), with the page that failed
    const ask = () => {
      void api<{ edition?: string; spaces?: unknown }>('/api/business').then((b) => { setEdition(b.edition); setSpaces(b.spaces); }, () => {});
      void reviewCount();
      void egress();
      void poll(true);
      receiptsTick();
    };
    ask();
    if (wantEgress) void openEgress(); // the dashboard's privacy pill led here (/manage#egress): What can leave this computer opens
    hooks.onBack = () => {
      const page = route.get().current;
      if (page && page !== 'settings') void loadSection(page);
      ask();
    };
    // the app starts the automatic history import by itself: the job line shows it within 15 s
    const look = () => {
      if (!app.get().gone && !document.hidden) {
        void poll(true);
        receiptsTick();
      }
    };
    const t = setInterval(look, 15000);
    const asks = setInterval(() => { if (!app.get().gone && !document.hidden) asksTick(); }, 2000); // a new AI app's first ask toasts within 2 s
    const vis = () => {
      if (!document.hidden) flash('wake', 700); // the eyes wake when the page shows again
      look();
    };
    document.addEventListener('visibilitychange', vis);
    return () => {
      off();
      hooks.onBack = () => {};
      clearInterval(t);
      clearInterval(asks);
      document.removeEventListener('visibilitychange', vis);
    };
  }, []);
}

// The one document: one Shell (the glass sidebar, a tab bar under 768 px, the page head with the privacy pill, the job line, the toasts, the confirm
// dialog and the gone banner) hosting two groups of pages. Home, Brain and Study are the dashboard group (dash/App.tsx's useDash); Chat, Needs you,
// Wrap-up and Vault & Settings are the app group. A click on the sidebar changes the group inside this document, so nothing reloads: both groups
// stay mounted (the other one hidden), and a page already seen comes back as it was. `where` (shell/nav.ts) says which group is on screen.
const nav = (id: NavId) => (ITEMS[id].entry === 'dash' ? showDash(id) : show(id, true));
export default function App() {
  const { current, focusSeq } = useStore(route);
  const st = useStore(app);
  const g = useStore(where).g, onApp = g === 'app';
  const d = useDash(!onApp);
  const gone = onApp ? st.gone : null; // the gone banner and the inert page belong to the app group; Home keeps its own read-only chip
  const appEdition = st.edition === 'student' ? 'student' : 'memory';

  useBoot();

  useLayoutEffect(() => {
    if (onApp && current) enterPage('app:' + current); // the counters and the tiles of a page shown again (pageEntry.ts); the dashboard group's own pages say it in useDash
  }, [onApp, current]);

  // a click on the sidebar moves focus to the page's h1 and the page to the top (INVENTORY 2.0)
  useEffect(() => {
    if (!focusSeq || !onApp) return;
    document.querySelector<HTMLElement>('main h1')?.focus({ preventScroll: true });
    arrive(current); // the top, or where this page was left on a way back (shell/scroll.ts)
  }, [focusSeq]);

  const meta = current === 'settings' ? SETTINGS : current ? META[current] : null;
  // tooltips warm up (TIP_TIMING, Tip.tsx)
  return (
    <Tooltip.Provider {...TIP_TIMING}>
      <ToastProvider>
        <a
          className="skip"
          href="#main"
          onClick={(e) => {
            e.preventDefault();
            const h1 = document.querySelector<HTMLElement>(onApp ? 'main h1' : `#view-${d.current} h1`);
            h1?.focus();
            h1?.scrollIntoView({ block: 'start' });
          }}
        >
          {t('Skip to the section')}
        </a>
        <PillContext.Provider value={<><Reconnecting /><LivePill /></>}>
          <Shell
            here={g}
            edition={d.edition ?? appEdition}
            current={onApp ? placeOf(current) : d.current}
            onNavigate={nav}
            onSearch={onApp ? openPalette : openDashPalette}
            live
            review={onApp ? st.review : d.review}
            inert={!!gone}
            capture={embedded() ? undefined : capture}
            sideSlot={<SpaceSlot />}
            sheetExtra={onApp ? <AppPrivateLock /> : d.sheetExtra}
            head={onApp && meta && <PageHead back={isSub(current) ? <BackLink href="#settings" onGo={() => show('settings', true)}>{SETTINGS.title}</BackLink> : undefined} title={meta.title} lead={meta.lede} date={false} lock={<AppPrivateLock />} pill={<><Reconnecting /><LocalBadge /></>} />}
            notice={onApp ? gone && <GoneBanner text={gone} /> : d.notice}
            headExtra={onApp ? undefined : d.headExtra}
            dock={onApp ? undefined : d.dock}
            busy={onApp ? undefined : d.busy}
            after={<><Announcer />{onApp && <JobLine />}</>}
          >
            {/* both groups stay mounted, the other hidden: a page already seen is back as it was, with no skeleton and no new fetch */}
            <div className="dgroup" hidden={onApp}>{d.body}</div>
            <div hidden={!onApp}>{current === 'settings' ? <SettingsIndex /> : current && <Section id={current} />}</div>
          </Shell>
        </PillContext.Provider>
        <ToastHost />
        <ConfirmHost />
        <EgressDialog />
        <AppPalette />
        <WelcomeDialog />
        {!onApp && d.overlays}
      </ToastProvider>
    </Tooltip.Provider>
  );
}
