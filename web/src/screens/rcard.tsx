/* RCard: R3c's one card per object. Board's DOM (section.board, .board-band, h2, .board-note) on R2's IndexCard, so the crease
   rule under the heading line and the rod-hole notch come from the primitive and every id, class and test hook stays.
   Props are Board's: title, note, action, id. `className` adds to the card. Rows inside are SettingsRow or Row (hairlines). */
import type { ReactNode } from 'react';
import IndexCard from '../IndexCard';
import './rcard.css';

export function RCard({ title, note, action, id, className, level = 2, children }: { level?: 2 | 3; title: string; note?: ReactNode; action?: ReactNode; id?: string; className?: string; children?: ReactNode }) {
  const H = `h${level}` as 'h2';
  return (
    <IndexCard as="section" id={id} aria-labelledby={id ? `${id}-h` : undefined} className={`board rc${className ? ' ' + className : ''}`}
      head={(
        <div className="board-band">
          <H id={id ? `${id}-h` : undefined}>{title}</H>
          {note != null && <span className="board-note">{note}</span>}
          {action}
        </div>
      )}>
      {children}
    </IndexCard>
  );
}
