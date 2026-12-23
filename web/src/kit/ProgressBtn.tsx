import { useEffect, useRef, useState, type ButtonHTMLAttributes, type MouseEvent, type ReactNode } from 'react';
import { doneStep } from './progressDone';

const DONE_MS = 900; // the check shows this long, then the button settles into its idle label

type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'onClick' | 'value'> & {
  /** 0 to 100 while the work reports a percent, null while it does not (a calm moving bar and words) */
  value: number | null;
  /** the work is running: the button fills and a click is ignored */
  busy: boolean;
  /** how the work ended, read the moment `busy` goes false: true ends in a check and `doneLabel`, false goes straight back to the idle label */
  ok?: boolean;
  /** the label while it runs: "Downloading 42%" (null: no percent yet) */
  busyLabel: (pct: number | null) => string;
  doneLabel: string;
  variant?: 'primary' | 'secondary' | 'ghost';
  size?: 'sm' | 'md' | 'lg';
  sm?: boolean;
  onClick?: (e: MouseEvent<HTMLButtonElement>) => unknown;
  /** the idle label */
  children: ReactNode;
};

/** A button that turns into its own progress bar (KEEPFOLD-PREMIUM-UI 4.3, number 6): the fill grows from the left inside it (transform only, 8% ink, 20% white on primary),
 *  the label says the percent in tabular figures, at the end a check and `doneLabel` for 900 ms, then the idle label. It keeps the width of the longest of its three
 *  labels while it is not idle, so nothing around it moves. A screen reader hears the percent at 25, 50, 75 and 100 only (a polite status), not every tick.
 *  Never `disabled` while busy: a click is ignored, so keyboard focus stays. Under reduced motion the fill snaps and the check shows without a scale. */
export default function ProgressBtn({ value, busy, ok = true, busyLabel, doneLabel, variant = 'secondary', size, sm, className, children, onClick, ...rest }: Props) {
  const [done, setDone] = useState(false);
  const was = useRef(busy), okNow = useRef(ok), timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => { okNow.current = ok; }); // runs before the effect below, so it reads `ok` as the run ended
  useEffect(() => {
    const step = doneStep(was.current, busy, okNow.current);
    was.current = busy;
    if (!step) return;
    clearTimeout(timer.current);
    setDone(step === 'show');
    if (step === 'show') timer.current = setTimeout(() => setDone(false), DONE_MS);
  }, [busy]); // not `ok`: a change of `ok` inside the 900 ms must not cut the timer
  useEffect(() => () => clearTimeout(timer.current), []);
  const pct = value == null ? null : Math.max(0, Math.min(100, Math.round(value)));
  const quarter = pct == null ? null : Math.floor(pct / 25) * 25;
  const shown = done ? doneLabel : busy ? busyLabel(pct) : children;
  const say = done ? doneLabel : busy ? busyLabel(quarter) : '';
  const moving = busy || done;
  const cls = `k-btn k-pbtn${className ? ' ' + className : ''}`;
  const sz = size ?? (sm ? 'sm' : undefined);
  return (
    <>
      <button
        type="button" {...rest} className={cls} data-variant={variant} data-size={sz}
        data-busy={busy || undefined} data-done={done ? '' : undefined} data-indeterminate={busy && pct == null ? '' : undefined}
        onClick={(e) => { if (!busy) onClick?.(e); }}
      >
        <span className="k-pbtn-bar" aria-hidden="true"><span className="k-pbtn-fill" style={pct == null ? undefined : { '--p': pct / 100 } as React.CSSProperties} /></span>
        <span className="k-pbtn-t">
          <span>{shown}</span>
          {moving && <span className="k-pbtn-size" aria-hidden="true"><span>{children}</span><span>{busyLabel(100)}</span><span>{doneLabel}</span></span>}
        </span>
      </button>
      <span className="visually-hidden" role="status" aria-live="polite">{say}</span>
    </>
  );
}
