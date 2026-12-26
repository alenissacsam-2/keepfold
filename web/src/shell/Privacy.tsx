import { Eye, EyeOff, HardDrive, LockOpen } from 'lucide-react';
import type { ReactNode } from 'react';
import { Icon, LockGlyph } from '../kit';
import Tip from '../Tip';
import { useMedia } from '../hooks';
import { t } from '../i18n';

type PillProps = {
  /** the privacy pill is a button when something opens from it (the app's "What can leave this computer" dialog) */
  onOpen?: () => void;
  /** where the pill leads when this page has no dialog of its own (the dashboard: the app's page, which opens it) */
  href?: string;
  /** words only a screen reader and a tooltip carry (what automatic call is on): the visible words never change */
  note?: string;
  busy?: boolean;
  /** the button's id and the id of its words (the app's tests find them) */
  id?: string;
  wordsId?: string;
  /** a fact the style never shows but data-on keeps for the tests: an automatic call is on */
  on?: boolean;
  /** hidden extras inside the pill */
  children?: ReactNode;
};

/** The privacy pill, the same on `/` and on every `/manage` page: a lock and "Kept on this computer" (just "Local" on a phone),
 *  neutral in style. A click opens what can leave this computer (here, or on the app's page); only a snapshot, which has no app, is a plain statement. */
export function PrivacyPill({ onOpen, href, note, busy, id, wordsId, on, children }: PillProps) {
  const phone = useMedia('(max-width: 767.98px)');
  const body = (
    <>
      <Icon icon={HardDrive} size={15} />
      <span id={wordsId}>{phone ? t('Local') : t('Kept on this computer')}</span>
      {note && <span className="visually-hidden">{note}</span>}
      {children}
    </>
  );
  return onOpen ? (
    <button type="button" id={id} className="k-pill k-pill-btn k-glass" data-on={on} title={note} aria-busy={busy || undefined} aria-haspopup="dialog" onClick={onOpen}>{body}</button>
  ) : href ? (
    <a id={id} className="k-pill k-pill-btn k-glass" href={href} title={note}>{body}</a>
  ) : (
    <span id={id} className="k-pill" title={note}>{body}</span>
  );
}

type LockProps = {
  /** private items are showing */
  on: boolean;
  busy?: boolean;
  onToggle: () => void;
  /** 32 px for a toolbar (the Brain's), not the 40 px chip of the page head */
  compact?: boolean;
  /** an eye (showing) or a crossed eye (hidden) in place of the lock: the Brain's toolbar, where a lock reads as a security setting */
  eye?: boolean;
};

/** The Private lock: one icon button that shows or hides private items. Presentational: the dashboard (dash/Notices.tsx) and the
 *  app (AppPrivateLock.tsx) each own the state behind it. `compact` is the toolbar size. */
export function PrivateLock({ on, busy, onToggle, compact, eye }: LockProps) {
  const label = on ? t('Hide private items') : t('Show private items');
  return (
    <Tip label={label} side="bottom" delay={eye ? 200 : undefined}>
      <button type="button" className="k-chip k-chip-icon" data-compact={compact || undefined} aria-label={label} aria-pressed={on} aria-busy={busy || undefined} onClick={onToggle}>
        <Icon icon={eye ? (on ? Eye : EyeOff) : on ? LockOpen : LockGlyph} size={16} />
      </button>
    </Tip>
  );
}
