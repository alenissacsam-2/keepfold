/* The dashboard's own copies of R2's paper primitives (IndexCard, Slip, DateLabel, NewTodayDot) and the drawer front. The dash bundle
   imports nothing new from the app's R2 files; the CSS is paper.css and drawer.css here (classes dc-*). */
import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect, useRef, useState, type ComponentPropsWithRef, type ElementType, type ReactNode } from 'react';
import { daysAgo } from '../time';
import './paper.css';

type CardProps = ComponentPropsWithRef<'div'> & { as?: ElementType; head?: ReactNode; callNo?: string; notch?: boolean; children?: ReactNode };

/** Paper, a crease rule under the heading line, a rod-hole notch at the bottom edge, a call number at the top right. */
export function IndexCard({ as: Tag = 'div', head, callNo, notch = true, className, children, ...rest }: CardProps) {
  return (
    <Tag className={`dc-card${notch ? ' dc-card-notch' : ''}${className ? ' ' + className : ''}`} {...rest}>
      {(head != null || callNo) && (
        <div className="dc-card-head">
          <div className="dc-card-head-t">{head}</div>
          {callNo && <span className="dc-callno">{callNo}</span>}
        </div>
      )}
      {children}
    </Tag>
  );
}

export type SlipRow = { id: string; title: string; callNo?: string; date?: ReactNode };

/** Today's list: the flap colour, a torn top edge, rows split by dotted crease rules. */
export function Slip({ title, rows, level = 2, id }: { title: string; rows: SlipRow[]; level?: 2 | 3 | 4; id?: string }) {
  const H = `h${level}` as 'h2';
  return (
    <section className="dc-slip" id={id} aria-labelledby={id ? `${id}-h` : undefined}>
      <div className="dc-slip-paper">
        <H className="dc-slip-title" id={id ? `${id}-h` : undefined}>{title}</H>
        <ul className="dc-slip-rows">
          {rows.map((r) => (
            <li key={r.id}>
              <span className="dc-slip-t">
                <span className="dc-slip-ti">{r.title}</span>
                {r.callNo && <span className="dc-callno">{r.callNo}</span>}
              </span>
              {r.date != null && <span className="dc-slip-d">{r.date}</span>}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

/** A date said in words as plain quiet text; the exact local time is its title and shows in a Tooltip after 500 ms of keyboard focus. */
export function DateLabel({ ts, words }: { ts: string; words?: string }) {
  const [tip, setTip] = useState(false);
  const t = useRef(0);
  useEffect(() => () => clearTimeout(t.current), []);
  const d = new Date(ts);
  if (isNaN(d.getTime())) return null;
  const exact = d.toLocaleString();
  return (
    <Tooltip.Root open={tip} onOpenChange={() => {}}>
      <Tooltip.Trigger
        render={
          <span
            className="dc-date"
            tabIndex={0}
            title={exact}
            onFocus={(e) => {
              if (e.currentTarget.matches(':focus-visible')) t.current = window.setTimeout(() => setTip(true), 500);
            }}
            onBlur={() => {
              clearTimeout(t.current);
              setTip(false);
            }}
          />
        }
      >
        {words ?? daysAgo(ts)}
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-pos" side="top" sideOffset={6}>
          <Tooltip.Popup className="tip">{exact}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

/** What moved today: one line led by a 7 px dot. At most one per screen. `on` is the ground: paper takes --vermilion, field --vermilion-ink. */
export function NewTodayDot({ on = 'field', children }: { on?: 'paper' | 'field'; children: ReactNode }) {
  return (
    <p className="dc-new" data-on={on}>
      <span className="dc-dot" aria-hidden="true" />
      <span>{children}</span>
    </p>
  );
}
