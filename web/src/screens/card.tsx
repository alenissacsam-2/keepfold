import type { ReactNode, Ref } from 'react';
import { State } from '../Board';
import Torn from '../Torn';
import IndexCard from '../IndexCard';
import { t } from '../i18n';
import '../r3d.css';

/* R3d: the card, the lifecycle chip and the empty line that Status, What AI apps were told, the notes folder, About you,
   Business, Updates and What's new share.

   Card: one IndexCard per object (a paper card, the rod-hole notch). Its heading line goes through IndexCard's head prop (the crease rule and the rod-hole come from the primitive) and keeps the old board's hooks
   (`.board`, `.board-band`, the h2's id `${id}-h`) so every test id and role holds. Rows inside (SettingsRow, Row,
   the screen's own fields) are split by inset hairlines (r3d.css), never a card in a card.
   LifeChip: one of the six lifecycle words as shape plus word, in ink (never colour alone, never vermilion).
   Empty: one sentence whose last words are the next action, and the action itself when there is a button. */

export function Card({ title, note, action, id, className, boxRef, headRef, children }: {
  title: ReactNode; note?: ReactNode; action?: ReactNode; id?: string; className?: string;
  boxRef?: Ref<HTMLElement>; headRef?: boolean; children?: ReactNode;
}) {
  return (
    <IndexCard as="section" ref={boxRef as Ref<HTMLDivElement>} className={`board r3-card${className ? ' ' + className : ''}`} id={id}
      aria-labelledby={id ? `${id}-h` : undefined}
      head={(
        <div className="board-band">
          <h2 id={id ? `${id}-h` : undefined} tabIndex={headRef ? -1 : undefined}>{title}</h2>
          {note != null && <span className="board-note">{note}</span>}
          {action}
        </div>
      )}>
      {children}
    </IndexCard>
  );
}

export type Life = 'queued' | 'searchable' | 'forming' | 'done' | 'delayed' | 'failed';
const LIFE: Record<Life, ['ok' | 'warn' | 'off' | 'bad', string]> = {
  queued: ['off', t('Queued')], searchable: ['ok', t('Searchable now')], forming: ['warn', t('Forming')],
  done: ['ok', t('Done')], delayed: ['warn', t('Delayed')], failed: ['bad', t('Failed')],
};
export const LifeChip = ({ k }: { k: Life }) => <span className="life-chip" data-life={k}><State s={LIFE[k][0]} word={LIFE[k][1]} /></span>;

/** An empty list's line. `kind`: first use (what this is and the one action that fills it), no results (what was searched and how to widen it),
 *  cleared (a quiet line). The action sits in the same line as the sentence. */
export function Empty({ kind, children, action }: { kind: 'first' | 'none' | 'cleared'; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="r3-empty" data-kind={kind}>
      <p>{children}</p>
      {action}
    </div>
  );
}

/** An error that stops a screen (e/error-banner.png): what happened in the first line, what did not change, then one-tap recovery. Ink and a torn
 *  glyph, never vermilion. It speaks (role alert) once, when it appears. */
export function Banner({ title, children, actions, id }: { title: string; children: ReactNode; actions: ReactNode; id?: string }) {
  return (
    <section className="r3-banner" id={id} role="alert">
      <span className="r3-banner-glyph"><Torn size={22} /></span>
      <div>
        <h2>{title}</h2>
        <p>{children}</p>
      </div>
      <div className="r3-banner-acts">{actions}</div>
    </section>
  );
}
