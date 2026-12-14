/* Slip: today's list. The flap colour, a torn top edge (a polygon clip, paper.css) and rows split by dotted crease rules. A row
   reads: the title, then the call number under it, then the date at the right (give a DateLabel, or plain text).

   Props:
     title   the slip's heading (an h2 by default; `level` changes it)
     rows    [{ id, title, callNo?, date? }]; `title` is text (note text is untrusted: it stays text)
     level   heading level 2 to 4 (default 2)
     id      DOM id; the heading gets `${id}-h` and labels the section */
import type { ReactNode } from 'react';
import './paper.css';

export type SlipRow = { id: string; title: string; callNo?: string; date?: ReactNode };

export default function Slip({ title, rows, level = 2, id }: { title: string; rows: SlipRow[]; level?: 2 | 3 | 4; id?: string }) {
  const H = `h${level}` as 'h2';
  return (
    <section className="slip-wrap" id={id} aria-labelledby={id ? `${id}-h` : undefined}>
      <div className="slip-paper">
        <H className="slip-title" id={id ? `${id}-h` : undefined}>{title}</H>
        <ul className="slip-rows">
          {rows.map((r) => (
            <li key={r.id}>
              <span className="slip-t">
                <span className="slip-ti">{r.title}</span>
                {r.callNo && <span className="callno">{r.callNo}</span>}
              </span>
              {r.date != null && <span className="slip-d">{r.date}</span>}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
