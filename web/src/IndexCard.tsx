/* IndexCard: paper, a 1 px rule border, a crease rule under the heading line, a rod-hole notch cut out of the bottom edge
   at the centre, and an optional call number at the top right (--text-3, tabular, condensed). Radius --radius-card (5 px):
   index cards are barely rounded; drawers and sheets take their own tokens. The ruled line is crease-coloured, never red.
   The card is the ground of its content; it is not glass.

   Props:
     head    the heading line, left (a title, or the review card's kind line); with `callNo` or `head` the crease rule shows
     callNo  the topic code (e.g. "QA76.9 .G7"), right of the heading line
     notch   the rod-hole at the bottom centre (default true)
     as      the element (default div); every other prop (ref, role, aria-*, tabIndex, data-*, className) goes to it */
import type { ComponentPropsWithRef, ElementType, ReactNode } from 'react';
import './paper.css';

type Props = ComponentPropsWithRef<'div'> & { as?: ElementType; head?: ReactNode; callNo?: string; notch?: boolean; children?: ReactNode };

export default function IndexCard({ as: Tag = 'div', head, callNo, notch = true, className, children, ...rest }: Props) {
  return (
    <Tag className={`icard${notch ? ' icard-notch' : ''}${className ? ' ' + className : ''}`} {...rest}>
      {(head != null || callNo) && (
        <div className="icard-head">
          <div className="icard-head-t">{head}</div>
          {callNo && <span className="callno">{callNo}</span>}
        </div>
      )}
      {children}
    </Tag>
  );
}
