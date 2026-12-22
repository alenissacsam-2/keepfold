import { Dialog } from '@base-ui/react/dialog';
import { useEffect, useLayoutEffect, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import { Badge, GridGlyph, Icon, PlusGlyph, SearchGlyph } from '../kit';
import { t } from '../i18n';
import { canMove } from '../motion';
import QuickCapture from './QuickCapture';
import ThemeControl from './ThemeControl';
import { ITEMS, hrefOf, places, type Edition, type Entry, type NavId, type NavItem } from './nav';

type Props = {
  here: Entry;
  edition: Edition;
  current: NavId | null;
  onNavigate: (id: NavId) => void;
  onSearch: () => void;
  review?: number;
  live: boolean;
  /** keeps a thought (POST /api/capture); without it the + is not drawn (the static export has no server) */
  capture?: (text: string) => Promise<void>;
  /** more controls in the More sheet, beside the sky toggle */
  extra?: ReactNode;
};

/** The phone's glass tab bar (under 768 px): Home, Brain, +, Study (Chat in the memory edition) and More. + opens quick
 *  capture; More opens a sheet with the rest of the sidebar. */
export default function PhoneTabs({ here, edition, current, onNavigate, onSearch, review = 0, live, capture, extra }: Props) {
  const [you, setYou] = useState(false);
  const [keep, setKeep] = useState(false);
  const fourth = ITEMS[edition === 'student' ? 'study' : 'chat'];
  const tabs = [ITEMS.home, ITEMS.brain, fourth].filter((it) => live || it.entry === 'dash');
  const inTabs = new Set<NavId>(tabs.map((it) => it.id));
  const rest = [...places(edition), ITEMS.settings].filter((it) => !inTabs.has(it.id) && it.id !== 'home' && (live || it.entry === 'dash'));
  const tab = (it: NavItem) => (
    <a key={it.id} className="ks-tab" href={hrefOf(it, here)} aria-current={it.id === current ? 'page' : undefined} onClick={(e) => go(e, it)}>
      <Icon icon={it.icon} size={24} /><span>{it.label}</span>
    </a>
  );
  const go = (e: MouseEvent, it: NavItem) => {
    if (it.entry !== here || e.ctrlKey || e.metaKey || e.shiftKey || (e as MouseEvent<HTMLAnchorElement>).button) return;
    e.preventDefault();
    setYou(false);
    onNavigate(it.id);
  };
  const youOn = rest.some((it) => it.id === current);
  // one lit pill under the active tab; it glides from tab to tab. The first paint, a key press, reduced motion and a resize jump instead.
  const bar = useRef<HTMLElement>(null);
  const lens = useRef<HTMLSpanElement>(null);
  const placed = useRef(false);
  const place = (glide: boolean) => {
    const box = bar.current, l = lens.current;
    const on = box?.querySelector<HTMLElement>('.ks-tab[aria-current]');
    if (!box || !l) return;
    l.toggleAttribute('data-off', !on);
    if (!on) return;
    const snap = !glide || !placed.current || !canMove();
    l.toggleAttribute('data-snap', snap);
    l.style.setProperty('--lens-x', `${on.offsetLeft}px`);
    l.style.setProperty('--lens-w', `${on.offsetWidth}px`);
    placed.current = true;
    if (snap) requestAnimationFrame(() => requestAnimationFrame(() => l.removeAttribute('data-snap')));
  };
  useLayoutEffect(() => place(true), [current, youOn, !!capture, live, edition]);
  useEffect(() => {
    const ro = new ResizeObserver(() => place(false));
    if (bar.current) ro.observe(bar.current);
    return () => ro.disconnect();
  }, []);
  return (
    <>
      <nav ref={bar} className="ks-tabs k-glass" aria-label={t('Sections')} data-capture={capture ? '' : undefined}>
        <span ref={lens} className="ks-tabs-lens" aria-hidden="true" data-off="" />
        {tab(tabs[0])}
        {tab(tabs[1])}
        {capture && (
          <button type="button" className="ks-keep" aria-label={t('Keep a thought')} aria-haspopup="dialog" data-sound="tap" onClick={() => setKeep(true)}><Icon icon={PlusGlyph} size={22} /></button>
        )}
        {tabs[2] && tab(tabs[2])}
        <button type="button" className="ks-tab" aria-haspopup="dialog" aria-expanded={you} aria-current={youOn ? 'true' : undefined} onClick={() => setYou(true)}>
          <Icon icon={GridGlyph} size={24} /><span>{t('More')}</span>
          {review > 0 && <><Badge className="ks-tab-n" aria-hidden="true">{review}</Badge><span className="visually-hidden">{t(', {n} waiting', { n: review })}</span></>}
        </button>
      </nav>
      {capture && <QuickCapture open={keep} onClose={() => setKeep(false)} capture={capture} />}
      <Dialog.Root open={you} onOpenChange={setYou}>
        <Dialog.Portal>
          <Dialog.Backdrop className="scrim ks-sheet-scrim" />
          <Dialog.Popup className="ks-sheet">
            <span className="ks-grab" aria-hidden="true" />
            <Dialog.Title render={<h2 />} className="ks-sheet-title">{t('More')}</Dialog.Title>
            <div className="ks-sheet-list">
              {rest.map((it) => (
                <a key={it.id} className="ks-item" href={hrefOf(it, here)} aria-current={it.id === current ? 'page' : undefined} onClick={(e) => go(e, it)}>
                  <Icon icon={it.icon} /><span className="ks-item-label">{it.label}</span>
                  {it.id === 'review' && review > 0 && <><Badge aria-hidden="true">{review}</Badge><span className="visually-hidden">{t(', {n} waiting', { n: review })}</span></>}
                </a>
              ))}
              <button type="button" className="ks-item" onClick={() => { setYou(false); onSearch(); }}>
                <Icon icon={SearchGlyph} /><span className="ks-item-label">{t('Search or do')}</span>
              </button>
            </div>
            <div className="ks-sheet-acts"><span className="ks-acts"><ThemeControl />{extra}</span></div>
          </Dialog.Popup>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
