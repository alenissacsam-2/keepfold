import { Tabs } from '@base-ui/react/tabs';
import { Download, Lock, LockOpen, Moon, Search, Settings, Sun } from 'lucide-react';
import type { ReactNode } from 'react';
import DotMatrix from '../DotMatrix';
import Mascot from '../Mascot';
import Tip from '../Tip';
import { useEyes } from '../eyes';
import { useMedia } from '../hooks';
import { useStore } from '../store';
import { useTheme } from '../theme';
import { applyUpdate, dash, setPrivate } from './store';
import { LIVE } from './mode';
import { openPalette } from './layers';
import { show } from './route';
import { TITLES, type Section } from './sections';

const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const fmtDay = (s: string) => (/^\d{4}-\d\d-\d\d$/.test(s) ? `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1]}` : s);

export function greeting(name: string, hour = new Date().getHours()): string {
  const g = hour >= 5 && hour < 12 ? 'Good morning' : hour >= 12 && hour < 17 ? 'Good afternoon' : hour >= 17 && hour < 22 ? 'Good evening' : 'Late night';
  return name ? `${g}, ${name}` : g;
}

// the half glyph of the egress badge: a state carried by shape, never by colour
const Half = () => (
  <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" focusable="false">
    <circle cx="5" cy="5" r="4" fill="none" stroke="currentColor" strokeWidth="1.5" />
    <path d="M5 1a4 4 0 0 1 0 8Z" fill="currentColor" />
  </svg>
);

function IconBtn({ label, children, ...rest }: { label: string; children: ReactNode } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <Tip label={label} side="bottom">
      <button type="button" className="dbtn" aria-label={label} {...rest}>
        {children}
      </button>
    </Tip>
  );
}

function ThemeButton() {
  const { day, toggle } = useTheme();
  const label = day ? 'Dark' : 'Light'; // what the button switches to
  return (
    <IconBtn label={label} onClick={toggle}>
      {day ? <Moon size={20} strokeWidth={1.75} aria-hidden="true" /> : <Sun size={20} strokeWidth={1.75} aria-hidden="true" />}
    </IconBtn>
  );
}

function LockButton() {
  const { priv } = useStore(dash);
  const label = priv ? 'Hide private items' : 'Show private items';
  const Ico = priv ? LockOpen : Lock;
  return (
    <IconBtn label={label} aria-pressed={priv} onClick={() => void setPrivate(!priv)}>
      <Ico size={20} strokeWidth={1.75} aria-hidden="true" />
    </IconBtn>
  );
}

// Installer mode: a button that restarts into the prepared update; any other mode: a link to Status,
// where Updates shows the command. Under 1300 px only the icon shows (the name stays).
function UpdateChip() {
  const u = useStore(dash).update;
  if (!LIVE || !u) return null;
  const installer = u.mode === 'installer';
  const title = `Restart to update: Keepfold ${u.version} is ready` + (installer ? '' : '. Status shows the command.');
  const inner = (
    <>
      <Download size={16} strokeWidth={1.75} aria-hidden="true" />
      <span className="chip-word">Restart to update</span>
    </>
  );
  return (
    <Tip label={title} side="bottom">
      {installer ? (
        <button type="button" className="chip chip-act" aria-label="Restart to update" onClick={() => void applyUpdate()}>{inner}</button>
      ) : (
        <a className="chip chip-act" href="/manage#status" aria-label="Restart to update">{inner}</a>
      )}
    </Tip>
  );
}

function StateChip() {
  const { home, stale } = useStore(dash);
  const hm = (home?.as_of ?? '').slice(11, 16);
  let text = '';
  if (!home) text = stale === 'key' ? 'Open Keepfold from the tray or Start menu.' : 'Loading your notes (up to a minute after Keepfold starts)';
  else if (LIVE && stale) text = stale === 'key' ? 'Open Keepfold from the tray or Start menu.' : `Keepfold is not answering. Your view is from ${hm}.`;
  else if (!LIVE && home.as_of && Date.now() - Date.parse(home.as_of) > 12 * 36e5) text = `A snapshot from ${fmtDay(home.day || home.as_of.slice(0, 10))}. Open Keepfold for the live view.`;
  if (!text) return null;
  return (
    <p className="chip chip-state" role="status">
      <Half />
      <span>{text}</span>
    </p>
  );
}

export default function Header({ sections, current }: { sections: Section[]; current: Section }) {
  const { home, stale } = useStore(dash);
  const narrow = useMedia('(max-width: 759.98px)');
  const eyes = useEyes();
  const asOf = home?.as_of ?? '';
  const hm = asOf.slice(11, 16);
  const day = home ? fmtDay(home.day || asOf.slice(0, 10)) : '';
  return (
    <header className="dtop" id="top" data-pages={home ? home.pages.length : undefined}>
      <div className="dash-eyes" data-eyes="" aria-hidden="true">
        <Mascot state={LIVE && stale ? 'sleep' : eyes} crop="eyes" size={32} />
      </div>
      <DotMatrix text="KEEPFOLD" size={narrow ? 2 : 3} label="Keepfold" />
      {home && <span className="dgreet">{greeting(home.owner?.name ?? '')}</span>}
      {home && !narrow && (
        <Tabs.List className="dtabs" aria-label="Sections" activateOnFocus>
          {sections.map((s) => (
            <Tabs.Tab key={s} value={s} id={`tab-${s}`} aria-controls={`view-${s}`} className="dtab">
              {TITLES[s]}
            </Tabs.Tab>
          ))}
        </Tabs.List>
      )}
      {home && narrow && (
        <select id="section-select" className="dsel" aria-label="Section" value={current} onChange={(e) => show(e.target.value)}>
          {sections.map((s) => <option key={s} value={s}>{TITLES[s]}</option>)}
        </select>
      )}
      <span className="dspace" />
      {hm && (
        <span className="dclock tabular" title={`Built ${day} ${asOf.slice(0, 4)}, ${hm}`}>
          <span className="dclock-as">As of </span>
          {hm}
        </span>
      )}
      <StateChip />
      <UpdateChip />
      {LIVE && <LockButton />}
      <IconBtn label="Search (Ctrl+K)" aria-keyshortcuts="Control+K" aria-haspopup="dialog" onClick={openPalette}>
        <Search size={20} strokeWidth={1.75} aria-hidden="true" />
      </IconBtn>
      {LIVE && (
        <Tip label="Settings" side="bottom">
          <a className="dbtn" href="/manage" aria-label="Settings">
            <Settings size={20} strokeWidth={1.75} aria-hidden="true" />
          </a>
        </Tip>
      )}
      <ThemeButton />
    </header>
  );
}

