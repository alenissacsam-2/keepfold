import { useEffect, useLayoutEffect, useRef, type MouseEvent, type ReactNode } from 'react';
import { Badge, FoldGlyph, Icon, Kbd, SearchGlyph, UnfoldGlyph } from '../kit';
import Logo from '../Logo';
import Tip from '../Tip';
import { t } from '../i18n';
import { ITEMS, hrefOf, places, type Edition, type Entry, type NavId, type NavItem } from './nav';
import ThemeControl from './ThemeControl';

type Props = {
  here: Entry;
  edition: Edition;
  current: NavId | null;
  folded: boolean;
  onFold: () => void;
  /** open this entry's search palette (Ctrl K) */
  onSearch: () => void;
  /** go to an item this entry owns, in place; the other entry's items are plain links */
  onNavigate: (id: NavId) => void;
  /** the Needs you count (the app knows it; zero hides the badge) */
  review?: number;
  /** false in the static export: everything the app owns is left out */
  live: boolean;
  /** a slot under the search row (the Business space picker) */
  slot?: ReactNode;
};

type RowProps = { item: NavItem; here: Entry; current: NavId | null; folded: boolean; badge?: number; /** the digit that opens it (the dashboard's 1 to n) */ key1?: string; onNavigate: (id: NavId) => void };
export function Row({ item, here, current, folded, badge, key1, onNavigate }: RowProps) {
  const on = item.id === current;
  const click = (e: MouseEvent<HTMLAnchorElement>) => {
    if (item.entry !== here || e.ctrlKey || e.metaKey || e.shiftKey || e.button) return; // another entry, or a new-tab click: the link does it
    e.preventDefault();
    onNavigate(item.id);
  };
  // the count is drawn (a badge, or a dot when folded) and said once: "Needs you, 3 waiting"
  const link = (
    <a className="ks-item" href={hrefOf(item, here)} aria-current={on ? 'page' : undefined} onClick={click}>
      <Icon icon={item.icon} />
      <span className="ks-item-label">{item.label}</span>
      {!!badge && !on && !folded && <Badge aria-hidden="true">{badge}</Badge>}
      {!!badge && folded && <span className="ks-dot" aria-hidden="true" />}
      {!!badge && <span className="visually-hidden">{t(', {n} waiting', { n: badge })}</span>}
    </a>
  );
  const name = badge ? t('{name}, {n} waiting', { name: item.label, n: badge }) : item.label;
  return folded ? <Tip label={key1 ? <>{name}<Kbd>{key1}</Kbd></> : name} side="right">{link}</Tip> : link;
}

/** The floating glass sidebar: wordmark, search, the places, then Vault & Settings and the theme control. Folds to an icon rail.
 *  One lens (the lit pill behind the active place) glides between the rows: it is placed from the active row's own box, so it
 *  follows the places and the settings row at the foot alike, and a resize moves it without a glide. */
export default function Sidebar({ here, edition, current, folded, onFold, onSearch, onNavigate, review = 0, live, slot }: Props) {
  const shown = places(edition).filter((it) => live || it.entry === 'dash');
  const Fold = folded ? UnfoldGlyph : FoldGlyph;
  // the dashboard's digit keys open its own sections in order (Home 1, Brain 2, Study 3): only there, and only for them
  const dashIds = shown.filter((it) => it.entry === 'dash').map((it) => it.id);
  const digit = (it: NavItem) => (here === 'dash' && it.entry === 'dash' ? String(dashIds.indexOf(it.id) + 1) : undefined);
  const side = useRef<HTMLElement>(null);
  const lens = useRef<HTMLSpanElement>(null);
  const place = (glide: boolean) => {
    const box = side.current, l = lens.current;
    if (!box || !l) return;
    const on = box.querySelector<HTMLElement>('.ks-item[aria-current="page"]');
    l.toggleAttribute('data-off', !on);
    if (!on) return;
    l.toggleAttribute('data-snap', !glide);
    l.style.setProperty('--lens-y', `${on.getBoundingClientRect().top - box.getBoundingClientRect().top}px`);
    if (!glide) requestAnimationFrame(() => requestAnimationFrame(() => l.removeAttribute('data-snap')));
  };
  useLayoutEffect(() => place(true), [current, folded, live, edition, !!slot]);
  useEffect(() => {
    const ro = new ResizeObserver(() => place(false));
    if (side.current) ro.observe(side.current);
    return () => ro.disconnect();
  }, []);
  return (
    <aside ref={side} className="ks-side k-glass" data-folded={folded || undefined}>
      <span ref={lens} className="ks-lens" aria-hidden="true" data-off="" />
      <div className="ks-brand">{folded ? <Logo variant="mark" size={28} on="ink" label={t('Keepfold')} /> : <b>{t('Keepfold')}</b>}</div>
      {folded ? (
        <Tip label={<>{t('Search or do')}<Kbd>{t('Ctrl K')}</Kbd></>} side="right">
          <button type="button" className="ks-search" aria-label={t('Search or do')} aria-keyshortcuts="Control+K" aria-haspopup="dialog" onClick={onSearch}><Icon icon={SearchGlyph} /></button>
        </Tip>
      ) : (
        <button type="button" className="ks-search" aria-keyshortcuts="Control+K" aria-haspopup="dialog" onClick={onSearch}>
          <Icon icon={SearchGlyph} /><span>{t('Search or do')}</span><Kbd>{t('Ctrl K')}</Kbd>
        </button>
      )}
      {!folded && slot}
      <nav className="ks-nav" aria-label={t('Sections')}>
        {shown.map((it) => <Row key={it.id} item={it} here={here} current={current} folded={folded} badge={it.id === 'review' ? review : undefined} key1={digit(it)} onNavigate={onNavigate} />)}
      </nav>
      <div className="ks-foot">
        {live && <Row item={ITEMS.settings} here={here} current={current} folded={folded} onNavigate={onNavigate} />}
        <div className="ks-ctl">
          <ThemeControl />
          <Tip label={folded ? t('Unfold the sidebar') : t('Fold the sidebar')} side="right">
            <button type="button" className="ks-fold" aria-label={folded ? t('Unfold the sidebar') : t('Fold the sidebar')} aria-expanded={!folded} onClick={onFold}>
              <Icon icon={Fold} />
            </button>
          </Tip>
        </div>
      </div>
    </aside>
  );
}
