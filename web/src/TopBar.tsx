import { t } from './i18n';
import Mascot from './Mascot';
import Torn from './Torn';
import { PaletteButton } from './AppPalette';
import { useEyes } from './eyes';
import { jobs } from './job';
import { route } from './route';
import { META } from './sections';
import { app } from './state';
import { useStore } from './store';
import './tabbar.css';

// Under 900 px the rail becomes an ink top bar: the live mascot at the left, then what has a consequence (glyph plus word, never
// only inside More), then the screen's title at the right. The sections are in the tab bar (TabBar.tsx) and its More sheet. The h1
// below names the screen for assistive tech, so the title here is decoration (aria-hidden); the bar is not a landmark.
// The flags: something automatic reaches the network (the Local badge's rows), a job is running, a job failed. Private mode has no
// state in the app yet: add its flag here when it does.
export default function TopBar() {
  const cur = useStore(route).current;
  const e = useStore(app).egress;
  const kind = useStore(jobs).view?.kind;
  const net = !!e && Array.isArray(e.rows) && e.rows.some((r) => r.on === true && !r.loopback);
  return (
    <div className="topbar">
      <div className="rail-eyes" data-eyes="" id="logo-slot">{/* the logo slot: the Home hero mascot travels in here (R4) */}
        <Mascot state={useEyes()} crop="bar" size={34} />
      </div>
      <div className="topbar-flags">
        {net && (
          <span className="flag" id="flag-net">
            <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" focusable="false"><circle cx="5" cy="5" r="4" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M5 1a4 4 0 0 1 0 8Z" fill="currentColor" /></svg>
            {t('Web access on')}
          </span>
        )}
        {kind === 'running' && <span className="flag" id="flag-job"><svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" focusable="false"><circle cx="5" cy="5" r="4" fill="none" stroke="currentColor" strokeWidth="1.5" /></svg>{t('Working on 1 task')}</span>}
        {kind === 'bad' && <a className="flag" id="flag-job" href="#jobline" onClick={(e) => { e.preventDefault(); document.getElementById('jobline')?.scrollIntoView({ block: 'end' }); }}><Torn size={12} />{t('A task failed. Open it')}</a>}
      </div>
      <PaletteButton className="rail-btn topbar-btn" />
      {cur && <p className="topbar-title" aria-hidden="true">{META[cur].title}</p>}
    </div>
  );
}
