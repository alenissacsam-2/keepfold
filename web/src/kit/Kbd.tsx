import type { HTMLAttributes } from 'react';

/** A keycap for a shortcut: one key per Kbd ("Ctrl", "K", "1"), a small rounded box. Decoration beside a name; the name stays in the control's own label. */
export default function Kbd({ className, ...rest }: HTMLAttributes<HTMLElement>) {
  const cls = `k-kbd${className ? ' ' + className : ''}`;
  return <kbd className={cls} {...rest} />;
}
