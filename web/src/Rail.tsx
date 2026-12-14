import { t } from './i18n';
import { Monitor, Moon, PanelLeftClose, PanelLeftOpen, Power, Search, Sun } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import DrawerFront from './DrawerFront';
import Mascot from './Mascot';
import SpaceSlot from './SpaceSlot';
import { openPalette } from './palette';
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

const needsName = (n: number) => t('Needs you, {n} waiting', { n });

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
  if (!folded) return <DrawerFront size="rail" label={meta.title} srText={needs ? t(', {n} waiting', { n: review }) : undefined} count={needs ? review : undefined} current={current} {...go} />;
  // folded: a plate with the section's icon; the pulled one is greige
  return (
    <Tip label={needs ? needsName(review) : meta.title}>
      <a className="rail-item" aria-current={current ? 'page' : undefined} {...go}>
        <span className="rail-ico">
          <Icon size={20} strokeWidth={1.75} aria-hidden="true" />
          {needs && <span className="rail-dot rail-dot-corner" aria-hidden="true" />}
        </span>
        <span className="visually-hidden">{meta.title}</span>
        {needs && <span className="visually-hidden">{t(', {n} waiting', { n: review })}</span>}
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
      <IconButton label={day ? t('Switch to the night theme') : t('Switch to the day theme')} onClick={toggle}>
        <span className="swap" data-day={day}>
          <Sun className="i-sun" size={20} strokeWidth={1.75} aria-hidden="true" />
          <Moon className="i-moon" size={20} strokeWidth={1.75} aria-hidden="true" />
        </span>
      </IconButton>
      {mode !== 'system' && (
        <IconButton label={t('Follow the system theme')} onClick={() => set('system')}>
          <Monitor size={20} strokeWidth={1.75} aria-hidden="true" />
        </IconButton>
      )}
    </>
  );
}

// The three-way choice (the More sheet): System, Light, Dark. System removes the stored choice.
const MODES: ThemeMode[] = ['system', 'light', 'dark'];
const modeName = (m: ThemeMode) => (m === 'light' ? t('Light') : m === 'dark' ? t('Dark') : t('System'));
export function ThemeChoice() {
  const { mode, set } = useTheme();
  return (
    <div className="theme-choice" role="radiogroup" aria-label={t('Theme')} data-i={MODES.indexOf(mode)}>
      {MODES.map((m) => (
        <button key={m} type="button" role="radio" aria-checked={mode === m} className="theme-opt" onClick={() => set(m)}>{modeName(m)}</button>
      ))}
    </div>
  );
}

export const askQuit = () => confirmDialog({
  title: t('Stop Keepfold?'), ok: t('Quit'), run: quit,
  body: <p>{t('Running jobs are cancelled; your notes folder is not affected.')}</p>,
});
export function QuitButton({ before }: { before?: () => void } = {}) {
  return (
    <IconButton label={t('Quit')} onClick={() => { before?.(); askQuit(); }}>
      <Power size={20} strokeWidth={1.75} aria-hidden="true" />
    </IconButton>
  );
}

export default function Rail({ open, toggle }: { open: boolean; toggle: () => void }) {
  const folded = !open;
  const Fold = open ? PanelLeftClose : PanelLeftOpen;
  const ref = useRef<HTMLElement>(null);
  const cur = useStore(route).current;
  const { review, edition } = useStore(app);
  // the shared indicator: one plate (the pulled-out drawer's greige) that moves to the current section. It is placed from the
  // current item's box; it slides on a pointer (200 ms ease-out) and is instant on a key or the first paint (drawer.css).
  useLayoutEffect(() => {
    const nav = ref.current;
    const ind = nav?.querySelector<HTMLElement>('.rail-ind');
    if (!nav || !ind) return undefined;
    const place = () => {
      const c = nav.querySelector<HTMLElement>('[aria-current="page"]');
      if (!c) {
        ind.style.setProperty('opacity', '0');
        return;
      }
      const n = nav.getBoundingClientRect(), b = c.getBoundingClientRect();
      ind.style.setProperty('opacity', '1');
      ind.style.setProperty('--x', `${b.left - n.left}px`);
      ind.style.setProperty('--y', `${b.top - n.top + nav.scrollTop}px`);
      ind.style.setProperty('--w', `${b.width}px`);
      ind.style.setProperty('--h', `${b.height}px`);
    };
    place();
    const f = requestAnimationFrame(() => ind.setAttribute('data-ready', ''));
    const ro = new ResizeObserver(place);
    ro.observe(nav);
    return () => {
      cancelAnimationFrame(f);
      ro.disconnect();
    };
  }, [cur, folded, review, edition]);
  return (
    <nav ref={ref} className="rail" aria-label={t('Sections')} data-folded={folded}>
      <span className="rail-ind" aria-hidden="true" />
      <Eyes size={40} />
      {!folded && <SpaceSlot className="space-slot" />}
      {GROUPS.map((g) => (
        <div key={g.id} role="group" aria-labelledby={`rail-${g.id}`} className="rail-group">
          <p id={`rail-${g.id}`} className={folded ? 'visually-hidden' : 'rail-head'}>{g.title}</p>
          {g.items.map((id) => (id === 'business' ? <BusinessSlot key={id} folded={folded} /> : <Item key={id} id={id} folded={folded} />))}
        </div>
      ))}
      <div className="rail-foot">
        <IconButton label={t('Search and actions')} onClick={openPalette}>
          <Search size={20} strokeWidth={1.75} aria-hidden="true" />
        </IconButton>
        <ThemeToggle />
        <IconButton label={open ? t('Fold the rail') : t('Unfold the rail')} onClick={toggle}>
          <Fold size={20} strokeWidth={1.75} aria-hidden="true" />
        </IconButton>
        <QuitButton />
      </div>
    </nav>
  );
}
