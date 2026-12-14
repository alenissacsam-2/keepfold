/* NewTodayDot: what moved today, one line led by a 7 px dot ("4 cards from Claude arrived today"). At most one per screen: it
   is the only vermilion in the app besides the mascot. The dot is decoration (aria-hidden); the line carries the meaning.
   `on` is the ground it sits on: "paper" (an index card or slip) takes --vermilion, "field" (the greige page, the default)
   takes --vermilion-ink, which holds 3:1 there (the brand vermilion is 2.78:1 on light greige). */
import type { ReactNode } from 'react';
import './paper.css';

export default function NewTodayDot({ on = 'field', children }: { on?: 'paper' | 'field'; children: ReactNode }) {
  return (
    <p className="new-today" data-on={on}>
      <span className="nt-dot" aria-hidden="true" />
      <span>{children}</span>
    </p>
  );
}
