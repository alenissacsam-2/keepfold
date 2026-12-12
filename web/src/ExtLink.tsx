import { ExternalLink } from 'lucide-react';
import type { ReactNode } from 'react';

/** A link out, drawn as a quiet button with the external icon (decorative: the name is the text).
    Only http(s) addresses are linked; anything else draws nothing.
    name: an accessible name that says it opens a website (it must start with the visible words). */
export default function ExtLink({ href, children, name }: { href?: string | null; children: ReactNode; name?: string }) {
  if (!href || !/^https?:\/\//i.test(href)) return null;
  return (
    <a className="btn btn-quiet" href={href} target="_blank" rel="noopener noreferrer" aria-label={name}>
      {children}
      <ExternalLink size={14} strokeWidth={1.75} aria-hidden="true" />
    </a>
  );
}
