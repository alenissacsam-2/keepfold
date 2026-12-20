import { useRef, type AnchorHTMLAttributes, type ButtonHTMLAttributes, type MouseEvent } from 'react';

type Common = { variant?: 'primary' | 'secondary' | 'ghost'; sm?: boolean };
type AsButton = Common & ButtonHTMLAttributes<HTMLButtonElement> & { href?: undefined };
type AsLink = Common & AnchorHTMLAttributes<HTMLAnchorElement> & { href: string };

/** A pill button, or a link drawn as one when it has an href. Primary is the one lit action of a screen.
 *  A click whose handler returns a promise marks the button `aria-busy` until it settles, and a second click meanwhile is ignored
 *  (never `disabled`: that would drop keyboard focus). */
export default function Btn(props: AsButton | AsLink) {
  const { variant = 'secondary', sm, className, ...rest } = props;
  const ref = useRef<HTMLButtonElement>(null);
  const cls = `k-btn${className ? ' ' + className : ''}`;
  if (rest.href !== undefined) return <a className={cls} data-variant={variant} data-sm={sm || undefined} {...(rest as AnchorHTMLAttributes<HTMLAnchorElement>)} />;
  const { onClick, ...btn } = rest as ButtonHTMLAttributes<HTMLButtonElement>;
  const click = (e: MouseEvent<HTMLButtonElement>) => {
    const b = ref.current;
    if (!b || b.getAttribute('aria-busy') === 'true') return;
    const r = onClick?.(e) as unknown as { then?: (a: () => void, b: () => void) => void } | void;
    if (!r || typeof r.then !== 'function') return;
    b.setAttribute('aria-busy', 'true');
    const done = () => b.removeAttribute('aria-busy');
    r.then(done, done);
  };
  return <button type="button" ref={ref} className={cls} data-variant={variant} data-sm={sm || undefined} {...btn} onClick={click} />;
}
