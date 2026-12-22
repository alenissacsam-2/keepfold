import { useEffect, useRef, useState, type ButtonHTMLAttributes, type KeyboardEvent, type ReactNode } from 'react';

export const HOLD_MS = 1200;
const HOLD_VAR = { '--hold-ms': `${HOLD_MS}ms` } as React.CSSProperties; // the fill's duration, one source (kit.css reads it)
const DONE_MS = 120; // the check shows this long before `onHold` runs

type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'onClick' | 'children'> & {
  /** runs once the button has been held for HOLD_MS */
  onHold: () => void;
  /** a bare activation (a screen reader or a switch sends a click with no press): open the confirm dialog instead */
  onOpen: () => void;
  variant?: 'danger' | 'ghost';
  children: ReactNode;
};

/** Hold to confirm, inline, for an irreversible action (no dialog first). A pointer or a held Enter or Space fills the button left to right over HOLD_MS;
 *  letting go early runs the fill back in 200 ms and does nothing. A key repeat is ignored. A bare click (assistive tech) calls `onOpen`, the dialog path. */
export default function HoldBtn({ onHold, onOpen, variant = 'danger', className, children, onPointerDown, onPointerUp, onPointerCancel, onKeyDown, onKeyUp, onBlur, ...rest }: Props) {
  const [phase, setPhase] = useState<'idle' | 'holding' | 'done'>('idle');
  const timer = useRef(0);
  const fired = useRef(false); // the hold completed: letting go now must not cancel `onHold`
  const pressed = useRef(false); // a pointer or key is down: its click is not a bare activation
  const start = () => {
    if (timer.current || fired.current) return;
    pressed.current = true;
    setPhase('holding');
    timer.current = window.setTimeout(() => {
      fired.current = true;
      setPhase('done');
      timer.current = window.setTimeout(() => {
        onHold();
        fired.current = false;
        timer.current = 0;
        setPhase('idle');
      }, DONE_MS);
    }, HOLD_MS);
  };
  const end = () => {
    if (!fired.current) {
      clearTimeout(timer.current);
      timer.current = 0;
      setPhase('idle');
    }
    setTimeout(() => { pressed.current = false; }, 0); // after the click a pointer release sends
  };
  useEffect(() => () => clearTimeout(timer.current), []);
  const cls = `k-btn k-hold${className ? ' ' + className : ''}`;
  const key = (e: KeyboardEvent) => e.key === 'Enter' || e.key === ' ';
  return (
    <button
      type="button" className={cls} style={HOLD_VAR} data-variant={variant} data-phase={phase} data-done={phase === 'done' ? '' : undefined} {...rest}
      onPointerDown={(e) => { onPointerDown?.(e); if (e.button === 0) { e.currentTarget.setPointerCapture?.(e.pointerId); start(); } }}
      onPointerUp={(e) => { onPointerUp?.(e); end(); }} onPointerCancel={(e) => { onPointerCancel?.(e); end(); }}
      onKeyDown={(e) => { onKeyDown?.(e); if (!key(e)) return; e.preventDefault(); if (!e.repeat) start(); }}
      onKeyUp={(e) => { onKeyUp?.(e); if (!key(e)) return; e.preventDefault(); end(); }}
      onBlur={(e) => { onBlur?.(e); end(); }}
      onClick={(e) => { e.preventDefault(); if (!pressed.current) onOpen(); }}
    >
      <span className="k-hold-fill" aria-hidden="true" />
      <span className="k-hold-t">{children}</span>
    </button>
  );
}
