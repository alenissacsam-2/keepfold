import { useCallback, useLayoutEffect, useRef, type Ref, type AnchorHTMLAttributes, type ButtonHTMLAttributes, type MouseEvent } from 'react';

type Common = { ref?: Ref<never>; variant?: 'primary' | 'secondary' | 'ghost' | 'quiet-link' | 'danger'; size?: 'sm' | 'md' | 'lg'; sm?: boolean };
type AsButton = Common & ButtonHTMLAttributes<HTMLButtonElement> & { href?: undefined };
type AsLink = Common & AnchorHTMLAttributes<HTMLAnchorElement> & { href: string };

/** A pill button, or a link drawn as one when it has an href. Primary is the one filled action of a view; a caption goes in a `<p className="k-cap">` under the button, never inside it.
 *  A click whose handler returns a promise marks the button `aria-busy` until it settles, and a second click meanwhile is ignored
 *  (never `disabled`: that would drop keyboard focus). While busy, and for 900 ms after a success (`data-done`), the button keeps the width it had, so a spinner or check never moves its neighbours. */
export default function Btn(props: AsButton | AsLink) {
  const { variant = 'secondary', size, sm, className, ref: outer, ...rest } = props;
  const ref = useRef<HTMLButtonElement>(null);
  const idle = useRef(0); // its width at the last click, before any spinner
  const cls = `k-btn${className ? ' ' + className : ''}`;
  const sz = size ?? (sm ? 'sm' : undefined);
  const busyProp = (rest as ButtonHTMLAttributes<HTMLButtonElement>)['aria-busy'];
  const busy = busyProp === true || busyProp === 'true';
  // a Tip (or any wrapper) hands its own ref in: keep ours too, or the busy width pin and the click guard lose the button
  const setRef = useCallback((el: HTMLButtonElement | null) => { ref.current = el; if (typeof outer === 'function') outer(el as never); else if (outer) (outer as { current: unknown }).current = el; }, [outer]);
  // an aria-busy that the parent drives (a Keep that awaits its own request): pin the width it had at the click, before the spinner paints
  useLayoutEffect(() => {
    const b = ref.current;
    if (!b || !busy || !idle.current) return;
    b.style.inlineSize = `${idle.current}px`;
    return () => { b.style.inlineSize = ''; };
  }, [busy]);
  if (rest.href !== undefined) return <a ref={outer as Ref<HTMLAnchorElement>} className={cls} data-variant={variant} data-size={sz} {...(rest as AnchorHTMLAttributes<HTMLAnchorElement>)} />;
  const { onClick, ...btn } = rest as ButtonHTMLAttributes<HTMLButtonElement>;
  const click = (e: MouseEvent<HTMLButtonElement>) => {
    const b = ref.current;
    if (!b || b.getAttribute('aria-busy') === 'true') return;
    idle.current = b.offsetWidth;
    const r = onClick?.(e) as unknown as { then?: (a: (v: unknown) => void, b: () => void) => void } | void;
    if (!r || typeof r.then !== 'function') return;
    b.style.inlineSize = `${idle.current}px`;
    b.setAttribute('aria-busy', 'true');
    const end = (ok: boolean) => {
      b.removeAttribute('aria-busy');
      if (!ok || b.hasAttribute('data-nodone')) { b.style.inlineSize = ''; return; } // data-nodone: a button that only moves on (Next) shows no check
      b.setAttribute('data-done', '');
      setTimeout(() => { b.removeAttribute('data-done'); b.style.inlineSize = ''; }, 900);
    };
    r.then((v) => end(v !== false), () => end(false)); // a handler that resolves false says it failed: no check
  };
  return <button type="button" ref={setRef} className={cls} data-variant={variant} data-size={sz} {...btn} onClick={click} />;
}
