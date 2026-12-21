import { Monitor } from 'lucide-react';
import type { MouseEvent, ReactNode } from 'react';
import { Badge, FoldGlyph, Icon, MoonGlyph, SearchGlyph, SunGlyph, UnfoldGlyph } from '../kit';
import Logo from '../Logo';
import Tip from '../Tip';
import { t } from '../i18n';
import { useTheme } from '../theme';
import { ITEMS, hrefOf, places, type Edition, type Entry, type NavId, type NavItem } from './nav';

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

// The sky toggle: one button flips day and night; beside it a second one follows the system theme (pressed while it does), drawn in every mode.
export function SkyToggle() {
  const { day, mode, set, toggle } = useTheme();
  return (
    <>
      <button type="button" className="ks-skytog" aria-label={day ? t('Switch to the night theme') : t('Switch to the day theme')} data-sound="tap" onClick={toggle}>
        <span data-on={day || undefined}><Icon icon={SunGlyph} size={16} /></span>
        <span data-on={!day || undefined}><Icon icon={MoonGlyph} size={16} /></span>
      </button>
      <Tip label={t('Follow the system theme')} side="right">
        <button type="button" className="ks-iconbtn" aria-label={t('Follow the system theme')} aria-pressed={mode === 'system'} data-sound="tap" onClick={() => set('system')}>
          <Icon icon={Monitor} size={16} />
        </button>
      </Tip>
    </>
  );
}

type RowProps = { item: NavItem; here: Entry; current: NavId | null; folded: boolean; badge?: number; onNavigate: (id: NavId) => void };
export function Row({ item, here, current, folded, badge, onNavigate }: RowProps) {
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
  return folded ? <Tip label={badge ? t('{name}, {n} waiting', { name: item.label, n: badge }) : item.label} side="right">{link}</Tip> : link;
}

/** The floating glass sidebar: wordmark, search, the places, then Vault & Settings and the sky toggle. Folds to an icon rail. */
export default function Sidebar({ here, edition, current, folded, onFold, onSearch, onNavigate, review = 0, live, slot }: Props) {
  const shown = places(edition).filter((it) => live || it.entry === 'dash');
  const Fold = folded ? UnfoldGlyph : FoldGlyph;
  return (
    <aside className="ks-side k-glass" data-folded={folded || undefined}>
      <div className="ks-brand">{folded ? <Logo variant="mark" size={28} on="ink" label={t('Keepfold')} /> : <b>{t('Keepfold')}</b>}</div>
      {folded ? (
        <Tip label={t('Search or do')} side="right">
          <button type="button" className="ks-search" aria-label={t('Search or do')} aria-keyshortcuts="Control+K" aria-haspopup="dialog" onClick={onSearch}><Icon icon={SearchGlyph} /></button>
        </Tip>
      ) : (
        <button type="button" className="ks-search" aria-keyshortcuts="Control+K" aria-haspopup="dialog" onClick={onSearch}>
          <Icon icon={SearchGlyph} /><span>{t('Search or do')}</span><kbd>{t('Ctrl K')}</kbd>
        </button>
      )}
      {!folded && slot}
      <nav className="ks-nav" aria-label={t('Sections')}>
        {shown.map((it) => <Row key={it.id} item={it} here={here} current={current} folded={folded} badge={it.id === 'review' ? review : undefined} onNavigate={onNavigate} />)}
      </nav>
      <div className="ks-foot">
        {live && <Row item={ITEMS.settings} here={here} current={current} folded={folded} onNavigate={onNavigate} />}
        <div className="ks-ctl">
          <SkyToggle />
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
