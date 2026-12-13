import { Monitor, Moon, PanelLeftClose, PanelLeftOpen, Power, Sun } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import DrawerFront from './DrawerFront';
import Mascot from './Mascot';
import Tip from './Tip';
import { quit } from './actions';
import { app } from './state';
import { confirmDialog } from './feedback';
import { useEyes } from './eyes';
import { useMedia, useReduced } from './hooks';
import { show, route } from './route';
import { GROUPS, HOME, META, type NavId } from './sections';
import { useStore } from './store';
import { useTheme, type ThemeMode } from './theme';

const RAIL = 'keepfold-rail';
const readRail = (): 'open' | 'folded' | null => {
  try {
    const v = localStorage.getItem(RAIL);
    return v === 'open' || v === 'folded' ? v : null;
  } catch {
    return null; /* storage off */
  }
};

/** Open or folded: the choice is remembered (localStorage); until then the width decides. */
export function useRail() {
  const wide = useMedia('(min-width: 1100px)');
  const [pref, setPref] = useState(readRail);
  const open = pref ? pref === 'open' : wide;
  return {
    open,
    toggle() {
      const next = open ? 'folded' : 'open';
      setPref(next);
      try {
        localStorage.setItem(RAIL, next);
      } catch {
        /* storage off */
      }
    },
  };
}

const needsName = (n: number) => `Needs you, ${n} waiting`;

function Eyes({ size }: { size: number }) {
  return (
    <div className="rail-eyes" data-eyes="">
      <Mascot state={useEyes()} crop="bar" size={size} />
    </div>
  );
}

function Item({ id, folded }: { id: NavId; folded: boolean }) {
  const cur = useStore(route).current;
  const { review } = useStore(app);
  const meta = id === 'home' ? HOME : META[id];
  const Icon = meta.icon;
  const current = id === cur;
  const needs = id === 'review' && review > 0;
  const go = {
    href: id === 'home' ? '/' : '#' + id,
    onClick: id === 'home' ? undefined : (e: React.MouseEvent) => {
      e.preventDefault();
      show(id, true);
    },
  };
  // open: a drawer front (the label in its holder, the count a plain number); the name is always "Needs you, N waiting"
  // (the label plus the hidden words), so it holds the visible words
  if (!folded) return <DrawerFront size="rail" label={meta.title} srText={needs ? `, ${review} waiting` : undefined} count={needs ? review : undefined} current={current} {...go} />;
  // folded: a plate with the section's icon; the pulled one is greige
  return (
    <Tip label={needs ? needsName(review) : meta.title}>
      <a className="rail-item" aria-current={current ? 'page' : undefined} {...go}>
        <span className="rail-ico">
          <Icon size={20} strokeWidth={1.75} aria-hidden="true" />
          {needs && <span className="rail-dot rail-dot-corner" aria-hidden="true" />}
        </span>
        <span className="visually-hidden">{meta.title}</span>
        {needs && <span className="visually-hidden">, {review} waiting</span>}
      </a>
    </Tip>
  );
}

// Business shows only for the business edition: it fades and grows in and out over 160 ms (S-5 R9); under reduced motion it just appears
function BusinessSlot({ folded }: { folded: boolean }) {
  const on = useStore(app).edition === 'business';
  const still = useReduced();
  const [out, setOut] = useState(false); // fading out: kept mounted for the 160 ms
  const was = useRef(on);
  useEffect(() => {
    const left = was.current && !on;
    was.current = on;
    if (!left || still) return undefined;
    setOut(true);
    const t = window.setTimeout(() => setOut(false), 160);
    return () => window.clearTimeout(t);
  }, [on, still]);
  // no AnimatePresence: the CSP forbids the style element it makes
  if (!on && !(out && !still)) return null;
  return <div className="rail-biz" data-out={on ? undefined : ''}><Item id="business" folded={folded} /></div>;
}

function IconButton({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <Tip label={label}>
      <button type="button" className="rail-btn" aria-label={label} onClick={onClick}>
        {children}
      </button>
    </Tip>
  );
}

// The rail: one button flips day and night; once a theme is chosen, a second one goes back to following the system.
export function ThemeToggle() {
  const { day, mode, set, toggle } = useTheme();
  return (
    <>
      <IconButton label={day ? 'Switch to the night theme' : 'Switch to the day theme'} onClick={toggle}>
        <span className="swap" data-day={day}>
          <Sun className="i-sun" size={20} strokeWidth={1.75} aria-hidden="true" />
          <Moon className="i-moon" size={20} strokeWidth={1.75} aria-hidden="true" />
        </span>
      </IconButton>
      {mode !== 'system' && (
        <IconButton label="Follow the system theme" onClick={() => set('system')}>
          <Monitor size={20} strokeWidth={1.75} aria-hidden="true" />
        </IconButton>
      )}
    </>
  );
}

// The three-way choice (the More sheet): System, Light, Dark. System removes the stored choice.
const MODES: [ThemeMode, string][] = [['system', 'System'], ['light', 'Light'], ['dark', 'Dark']];
export function ThemeChoice() {
  const { mode, set } = useTheme();
  return (
    <div className="theme-choice" role="radiogroup" aria-label="Theme">
      {MODES.map(([m, label]) => (
        <button key={m} type="button" role="radio" aria-checked={mode === m} className="theme-opt" onClick={() => set(m)}>{label}</button>
      ))}
    </div>
  );
}

export const askQuit = () => confirmDialog({
  title: 'Stop Keepfold?', ok: 'Quit', run: quit,
  body: <p>Running jobs are cancelled; your notes folder is not affected.</p>,
});
export function QuitButton({ before }: { before?: () => void } = {}) {
  return (
    <IconButton label="Quit" onClick={() => { before?.(); askQuit(); }}>
      <Power size={20} strokeWidth={1.75} aria-hidden="true" />
    </IconButton>
  );
}

export default function Rail({ open, toggle }: { open: boolean; toggle: () => void }) {
  const folded = !open;
  const Fold = open ? PanelLeftClose : PanelLeftOpen;
  return (
    <nav className="rail" aria-label="Sections" data-folded={folded}>
      <Eyes size={40} />
      {GROUPS.map((g) => (
        <div key={g.id} role="group" aria-labelledby={`rail-${g.id}`} className="rail-group">
          <p id={`rail-${g.id}`} className={folded ? 'visually-hidden' : 'rail-head'}>{g.title}</p>
          {g.items.map((id) => (id === 'business' ? <BusinessSlot key={id} folded={folded} /> : <Item key={id} id={id} folded={folded} />))}
        </div>
      ))}
      <div className="rail-foot">
        <ThemeToggle />
        <IconButton label={open ? 'Fold the rail' : 'Unfold the rail'} onClick={toggle}>
          <Fold size={20} strokeWidth={1.75} aria-hidden="true" />
        </IconButton>
        <QuitButton />
      </div>
    </nav>
  );
}
