import type { ComponentProps } from 'react';

const cls = (base: string, extra?: string) => (extra ? `${base} ${extra}` : base);

/** A text box. The default look is the settings field: a 40 px box, a hairline ring, one opaque fill. `look="line"` is a search line (the palette): no box, a hairline under it.
 *  Any input attribute passes through; a page's own class (a width, a font size) beats the skin. */
export function Input({ look, className, ...rest }: ComponentProps<'input'> & { look?: 'field' | 'line' }) {
  return <input className={cls(look === 'line' ? 'k-line' : 'k-in', className)} {...rest} />;
}

/** The same box for several lines (browsing's domain lists, X-ray's text). */
export function Textarea({ className, ...rest }: ComponentProps<'textarea'>) {
  return <textarea className={cls('k-in', className)} {...rest} />;
}
