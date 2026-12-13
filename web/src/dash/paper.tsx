/* The dashboard's own copies of R2's paper primitives (NewTodayDot) and the drawer front. The dash bundle
   imports nothing new from the app's R2 files; the CSS is paper.css and drawer.css here (classes dc-*). */
import type { ReactNode } from 'react';
import './paper.css';

/** What moved today: one line led by a 7 px dot. At most one per screen. `on` is the ground: paper takes --vermilion, field --vermilion-ink. */
export function NewTodayDot({ on = 'field', children }: { on?: 'paper' | 'field'; children: ReactNode }) {
  return (
    <p className="dc-new" data-on={on}>
      <span className="dc-dot" aria-hidden="true" />
      <span>{children}</span>
    </p>
  );
}
