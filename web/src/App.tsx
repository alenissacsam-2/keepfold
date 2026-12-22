import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect } from 'react';
import JobLine from './JobLine';
import AppPrivateLock from './AppPrivateLock';
import LocalBadge from './LocalBadge';
import Section from './Section';
import SettingsIndex from './SettingsIndex';
import SpaceSlot from './SpaceSlot';
import './ShellStory';
import { egress, receiptsTick, reviewCount, setEdition } from './actions';
import { api, embedded, hooks } from './api';
import { app, setSpaces } from './state';
import AppPalette from './AppPalette';
import EgressDialog, { openEgress } from './EgressDialog';
import WelcomeDialog from './setup/welcome';
import { Announcer, ConfirmHost, ToastHost, ToastProvider } from './feedback';
import { flash } from './eyes';
import { t } from './i18n';
import { poll } from './job';
import { loadSection } from './lifecycle';
import Reconnecting from './Reconnecting';
import { openPalette } from './palette';
import { boot, route, show } from './route';
import { META, SETTINGS, isSub, placeOf } from './sections';
import { useStore } from './store';
import BackLink from './shell/BackLink';
import { arrive } from './shell/scroll';
import PageHead from './shell/PageHead';
import Shell from './shell/Shell';

// Keeps a thought through the app's own capture route (the phone's + opens the sheet that calls this).
const capture = (text: string) => api('/api/capture', { text }).then(() => undefined);

// The shell: the glass sidebar (a tab bar under 768 px), the page head with the privacy pill, the page, the job line, the
// toasts, the confirm dialog and the gone banner. A page with no screen yet is one sheet that links to the current app.
export default function App() {
  const { current, focusSeq } = useStore(route);
  const st = useStore(app);
  const gone = st.gone;

  useEffect(() => {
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
    // the dashboard's privacy pill leads here (/manage?egress): open What can leave this PC, then drop the mark so a reload does not
    const link = new URL(location.href);
    if (link.searchParams.has('egress')) {
      link.searchParams.delete('egress');
      history.replaceState(null, '', link.pathname + link.search + link.hash);
      void openEgress();
    }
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
    const vis = () => {
      if (!document.hidden) flash('wake', 700); // the eyes wake when the page shows again
      look();
    };
    document.addEventListener('visibilitychange', vis);
    return () => {
      off();
      hooks.onBack = () => {};
      clearInterval(t);
      document.removeEventListener('visibilitychange', vis);
    };
  }, []);

  // a click on the sidebar moves focus to the page's h1 and the page to the top (INVENTORY 2.0)
  useEffect(() => {
    if (!focusSeq) return;
    document.querySelector<HTMLElement>('main h1')?.focus({ preventScroll: true });
    arrive(current); // the top, or where this page was left on a way back (shell/scroll.ts)
  }, [focusSeq]);

  const meta = current === 'settings' ? SETTINGS : current ? META[current] : null;
  // tooltips warm up: the first opens after 500 ms, its neighbours then open at once for 300 ms
  return (
    <Tooltip.Provider delay={500} timeout={300}>
      <ToastProvider>
        <a
          className="skip"
          href="#main"
          onClick={(e) => {
            e.preventDefault();
            const h1 = document.querySelector<HTMLElement>('main h1');
            h1?.focus();
            h1?.scrollIntoView({ block: 'start' });
          }}
        >
          {t('Skip to the section')}
        </a>
        <Shell
          here="app"
          edition={st.edition === 'student' ? 'student' : 'memory'}
          current={placeOf(current)}
          onNavigate={(id) => show(id, true)}
          onSearch={openPalette}
          live
          review={st.review}
          inert={!!gone}
          capture={embedded() ? undefined : capture}
          sideSlot={<SpaceSlot />}
          sheetExtra={<AppPrivateLock />}
          head={meta && <PageHead back={isSub(current) ? <BackLink href="#settings" onGo={() => show('settings', true)}>{SETTINGS.title}</BackLink> : undefined} title={meta.title} lead={meta.lede} date={false} lock={<AppPrivateLock />} pill={<><Reconnecting /><LocalBadge /></>} />}
          notice={gone && (
            <p id="gone" className="gone" role="alert">
              {gone}
            </p>
          )}
          after={<><Announcer /><JobLine /></>}
        >
          {current === 'settings' ? <SettingsIndex /> : current && <Section id={current} />}
        </Shell>
        <ToastHost />
        <ConfirmHost />
        <EgressDialog />
        <AppPalette />
        <WelcomeDialog />
      </ToastProvider>
    </Tooltip.Provider>
  );
}
