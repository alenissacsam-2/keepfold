import { m } from 'motion/react';
import { Moon, PanelLeftClose, PanelLeftOpen, Power, Sun } from 'lucide-react';
import { useState } from 'react';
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
import { useTheme } from './theme';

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
      <Mascot state={useEyes()} crop="eyes" size={size} />
    </div>
  );
}

function Tab() {
  const still = useReduced();
  // the current item's sheet tab slides between items (220 ms, --ease-fold); reduced motion: no slide
  return still ? <span className="rail-tab" /> : <m.span layoutId="rail-tab" className="rail-tab" transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }} />;
}

function Item({ id, folded }: { id: NavId; folded: boolean }) {
  const cur = useStore(route).current;
  const { edition, review } = useStore(app);
  if (id === 'business' && edition !== 'business') return null;
  const meta = id === 'home' ? HOME : META[id];
  const Icon = meta.icon;
  const current = id === cur;
  const needs = id === 'review' && review > 0;
  const link = (
    <a
      className="rail-item"
      href={id === 'home' ? '/' : '#' + id}
      aria-current={current ? 'page' : undefined}
      onClick={id === 'home' ? undefined : (e) => {
        e.preventDefault();
        show(id, true);
      }}
    >
      {current && <Tab />}
      <span className="rail-ico">
        <Icon size={20} strokeWidth={1.75} aria-hidden="true" />
        {needs && folded && <span className="rail-dot rail-dot-corner" aria-hidden="true" />}
      </span>
      <span className={folded ? 'visually-hidden' : 'rail-label'}>{meta.title}</span>
      {/* the name is always "Needs you, N waiting": the label plus this, so it holds the visible words */}
      {needs && <span className="visually-hidden">, {review} waiting</span>}
      {needs && !folded && (
        <span className="rail-need" aria-hidden="true">
          <span className="rail-dot" />
          {review}
        </span>
      )}
    </a>
  );
  return folded ? <Tip label={needs ? needsName(review) : meta.title}>{link}</Tip> : link;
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

export function ThemeToggle() {
  const { day, toggle } = useTheme();
  return (
    <IconButton label={day ? 'Switch to the night theme' : 'Switch to the day theme'} onClick={toggle}>
      <span className="swap" data-day={day}>
        <Sun className="i-sun" size={20} strokeWidth={1.75} aria-hidden="true" />
        <Moon className="i-moon" size={20} strokeWidth={1.75} aria-hidden="true" />
      </span>
    </IconButton>
  );
}

export const askQuit = () => confirmDialog({
  title: 'Stop Keepfold?', ok: 'Quit', run: quit,
  body: <p>Running jobs are cancelled; your notes folder is not affected.</p>,
});
export function QuitButton() {
  return (
    <IconButton label="Quit" onClick={askQuit}>
      <Power size={20} strokeWidth={1.75} aria-hidden="true" />
    </IconButton>
  );
}

export default function Rail({ open, toggle }: { open: boolean; toggle: () => void }) {
  const folded = !open;
  const Fold = open ? PanelLeftClose : PanelLeftOpen;
  return (
    <nav className="rail" aria-label="Sections" data-folded={folded}>
      <Eyes size={64} />
      {GROUPS.map((g) => (
        <div key={g.id} role="group" aria-labelledby={`rail-${g.id}`} className="rail-group">
          <p id={`rail-${g.id}`} className={folded ? 'visually-hidden' : 'rail-head'}>{g.title}</p>
          {g.items.map((id) => <Item key={id} id={id} folded={folded} />)}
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
