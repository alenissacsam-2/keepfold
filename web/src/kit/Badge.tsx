import type { HTMLAttributes } from 'react';

/** A count in an ember capsule (Needs you). White on #BA4E36 holds 4.96:1. */
export default function Badge({ className, ...rest }: HTMLAttributes<HTMLSpanElement>) {
  return <span className={`k-badge${className ? ' ' + className : ''}`} {...rest} />;
}
