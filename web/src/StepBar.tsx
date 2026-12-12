/* StepBar: stepped progress. Setup's bar ("2 of 5 done") and the welcome guide's #wg-bar ("Step 2 of 4") share it.
   A 6 px track in --color-crease cut into `total` segments with 2 px gaps; the first `done` fill with ink from the left
   (scaleX, 220 ms, --ease-fold), each from where it was last drawn. The words cross-fade on change (160 ms).
   role=progressbar with aria-valuenow, aria-valuemax and aria-valuetext (the words). Under reduced motion the fill
   jumps (theme.css turns every transition off) and the words swap at once.

   Props:
     done    segments filled (0..total)
     total   number of segments
     label   the words: "N of M done", "Step N of 4"; also the aria-valuetext
     name    the progressbar's accessible name ("Setup progress", "Welcome guide progress")
     id      DOM id of the progressbar (#wg-bar)
     text    false: draw no words under the bar (the caller shows `label` itself, e.g. with <StepText>); default true

   StepText { label }: the cross-fading words alone, 12.5 px ink-soft, tabular. */
import { useRef } from 'react';
import { useReduced } from './hooks';

export function StepText({ label, current }: { label: string; current?: boolean }) {
  const still = useReduced();
  const was = useRef(label); // the first words show at once; only a change fades in
  const changed = was.current !== label;
  was.current = label;
  return <span key={label} className={'sb-text' + (changed && !still ? ' sb-in' : '')} aria-current={current ? 'step' : undefined}>{label}</span>;
}

export default function StepBar({ done, total, label, name, id, text = true }: {
  done: number; total: number; label: string; name: string; id?: string; text?: boolean;
}) {
  return (
    <div className="stepbar">
      <div id={id} className="sb-track" role="progressbar" aria-label={name} aria-valuemin={0} aria-valuemax={total} aria-valuenow={done} aria-valuetext={label}>
        {Array.from({ length: total }, (_, i) => (
          <span key={i} className="sb-seg" data-done={i < done ? '' : undefined}><span className="sb-fill" /></span>
        ))}
      </div>
      {text && <StepText label={label} />}
    </div>
  );
}
