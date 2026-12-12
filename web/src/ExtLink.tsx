import { ExternalLink } from 'lucide-react';
import type { ReactNode } from 'react';

/** A link out, drawn as a quiet button with the external icon (decorative: the name is the text).
    Only http(s) addresses are linked; anything else draws nothing. */
export default function ExtLink({ href, children }: { href?: string | null; children: ReactNode }) {
  if (!href || !/^https?:\/\//i.test(href)) return null;
  return (
    <a className="btn btn-quiet" href={href} target="_blank" rel="noopener noreferrer">
      {children}
      <ExternalLink size={14} strokeWidth={1.75} aria-hidden="true" />
    </a>
  );
}
