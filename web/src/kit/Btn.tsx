import type { AnchorHTMLAttributes, ButtonHTMLAttributes } from 'react';

type Common = { variant?: 'primary' | 'secondary' | 'ghost'; sm?: boolean };
type AsButton = Common & ButtonHTMLAttributes<HTMLButtonElement> & { href?: undefined };
type AsLink = Common & AnchorHTMLAttributes<HTMLAnchorElement> & { href: string };

/** A pill button, or a link drawn as one when it has an href. Primary is the one lit action of a screen. */
export default function Btn(props: AsButton | AsLink) {
  const { variant = 'secondary', sm, className, ...rest } = props;
  const cls = `k-btn${className ? ' ' + className : ''}`;
  if (rest.href !== undefined) return <a className={cls} data-variant={variant} data-sm={sm || undefined} {...(rest as AnchorHTMLAttributes<HTMLAnchorElement>)} />;
  return <button type="button" className={cls} data-variant={variant} data-sm={sm || undefined} {...(rest as ButtonHTMLAttributes<HTMLButtonElement>)} />;
}
