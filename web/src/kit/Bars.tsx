import { useLayoutEffect, useRef } from 'react';
import Tip from '../Tip';
import { CSS_EASE, DUR, canMove } from '../motion';

const clamp = (v: number) => Math.max(6, Math.min(100, v));

/** A bar that moved from `from` % to `to` % of the row: it starts at the old height by a scaleY from its foot and runs to its own (transform only, no height
 *  animation); its count is scaled back the other way, so the digits are never squashed. */
function grow(bar: HTMLElement, from: number, to: number) {
  const opts = { duration: DUR.number, easing: CSS_EASE.out };
  bar.animate({ transform: [`scaleY(${from / to})`, 'none'] }, opts);
  bar.querySelector('.k-bars-n')?.animate({ transform: [`scaleY(${to / from})`, 'none'] }, opts);
}

/** A small bar chart, one lit bar. `values` are 0 to 100 (bar height in %); `lit` is the index of the bar that is drawn in ink (today); `tips` are the hover values; `counts` writes each non-zero value above its bar (12 px, the chart's label already names every one for a screen reader). A new set of values runs the bars to their new heights over --dur-number, from the old ones (not on the first draw, and not after a key or under reduced motion). */
export default function Bars({ values, lit, labels, label, tips, counts }: { values: number[]; lit?: number; labels?: string[]; label?: string; tips?: string[]; counts?: number[] }) {
  const row = useRef<HTMLDivElement>(null), was = useRef<number[] | null>(null);
  useLayoutEffect(() => {
    const before = was.current, now = values.map(clamp);
    was.current = now;
    if (!before || !canMove()) return;
    row.current?.querySelectorAll<HTMLElement>(':scope > b').forEach((bar, i) => {
      if (before[i] != null && before[i] !== now[i]) grow(bar, before[i], now[i]);
    });
  });
  return (
    <div className="k-bars" role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true} data-counts={counts ? '' : undefined}>
      <div className="k-bars-row" ref={row}>
        {values.map((v, i) => {
          const bar = <b key={i} data-lit={i === lit || undefined} data-zero={v <= 0 || undefined} style={{ height: `${clamp(v)}%` }}>{counts && counts[i] > 0 && <i className="k-bars-n" aria-hidden="true">{counts[i]}</i>}</b>;
          return tips?.[i] ? <Tip key={i} label={tips[i]} side="top">{bar}</Tip> : bar;
        })}
      </div>
      {labels && <div className="k-bars-days" translate="no">{labels.map((l, i) => <span key={i} data-lit={i === lit || undefined}>{l}</span>)}</div>}
    </div>
  );
}
