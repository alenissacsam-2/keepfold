import { ChevronLeft } from 'lucide-react';
import { useEffect, type MouseEvent } from 'react';
import { markBack } from './scroll';

type Props = {
  /** where it goes: a hash on this page */
  href: string;
  /** go there in place (the page's own router); without it the link is followed */
  onGo?: () => void;
  children: string;
};

// Esc goes back too, but only when nothing else wants the key: no field, dialog, menu or palette is open
const free = (e: KeyboardEvent) => !e.defaultPrevented && !e.ctrlKey && !e.metaKey && !e.altKey
  && !(e.target as HTMLElement | null)?.closest?.('input, textarea, select, [contenteditable], [role="dialog"], [role="listbox"], [role="menu"]')
  && !document.querySelector('[data-open], [aria-haspopup][aria-expanded="true"], .scrim');

/** The one back link of every sub-page: a text button at the top left, above the page title (the PageHead's `back`, or the head's
 *  first row), the same size and place on Study's path pages and Vault & Settings' pages. */
export default function BackLink({ href, onGo, children }: Props) {
  useEffect(() => {
    if (!onGo) return;
    const f = (e: KeyboardEvent) => { if (e.key === 'Escape' && free(e)) { markBack(); onGo(); } };
    addEventListener('keydown', f);
    return () => removeEventListener('keydown', f);
  }, [onGo]);
  const click = (e: MouseEvent) => {
    if (!onGo || e.ctrlKey || e.metaKey || e.shiftKey || e.button) return; // a new-tab click: the link does it
    e.preventDefault();
    markBack();
    onGo();
  };
  return <a className="ks-back" href={href} onClick={click}><ChevronLeft aria-hidden="true" />{children}</a>;
}
