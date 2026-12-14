import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect } from 'react';
import Header from './Header';
import JobLine from './JobLine';
import Rail, { useRail } from './Rail';
import Section from './Section';
import TabBar from './TabBar';
import './ShellStory';
import TopBar from './TopBar';
import { egress, receiptsTick, reviewCount, setEdition } from './actions';
import { api, embedded } from './api';
import { app, setSpaces } from './state';
import AppPalette from './AppPalette';
import EgressDialog from './EgressDialog';
import WelcomeDialog from './setup/welcome';
import { Announcer, ConfirmHost, ToastHost, ToastProvider } from './feedback';
import { flash } from './eyes';
import { useMedia } from './hooks';
import { t } from './i18n';
import { poll } from './job';
import { boot, route } from './route';
import { useStore } from './store';


// The shell: the ink rail of drawer fronts (an ink top bar and a tab bar under 900 px), the header row, the section, the job line, the
// toasts, the confirm dialog and the gone banner. A section with no screen yet is one sheet that links to the current app.
export default function App() {
  const { current } = useStore(route);
  const gone = useStore(app).gone;
  const narrow = useMedia('(max-width: 899.98px)');
  const rail = useRail();

  useEffect(() => {
    const off = boot();
    if (embedded()) return off; // the snapshot has no server: nothing is asked
    void api<{ edition?: string; spaces?: unknown }>('/api/business').then((b) => { setEdition(b.edition); setSpaces(b.spaces); }, () => {});
    void reviewCount();
    void egress();
    void poll(true);
    receiptsTick();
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
      clearInterval(t);
      document.removeEventListener('visibilitychange', vis);
    };
  }, []);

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
        <div className="shell" data-rail={rail.open ? 'open' : 'folded'}>
          <div inert={!!gone} className="rail-slot">
            {narrow ? <><TopBar /><TabBar /></> : <Rail open={rail.open} toggle={rail.toggle} />}
          </div>
          <div className="col">
            <Header />
            <main id="main">
              {gone && (
                <p id="gone" className="gone" role="alert">
                  {gone}
                </p>
              )}
              <div className="page" inert={!!gone}>
                {current && <Section id={current} />}
              </div>
              <Announcer />
              <JobLine />
            </main>
          </div>
        </div>
        <ToastHost />
        <ConfirmHost />
        <EgressDialog />
        <AppPalette />
        <WelcomeDialog />
      </ToastProvider>
    </Tooltip.Provider>
  );
}
