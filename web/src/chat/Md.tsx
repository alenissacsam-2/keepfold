import { Children, cloneElement, isValidElement, type ReactElement, type ReactNode } from 'react';
import { md } from '../dash/md';
import { langOf, t } from '../i18n';

/* Chat's text is the shared md() (dash/md.ts: the one Markdown path, text children only, no link,
   no image). Two things Chat adds on top of its output, without touching it: `[n]` citation chips
   (a string child outside code is split on the markers) and the streaming caret (inside the last
   paragraph or list item). */
export type Cite = (n: string) => void;

const MARK = /(\[\d+(?:\s*,\s*\d+)*\])/;

function chips(n: ReactNode, cite: Cite, open?: string | null): ReactNode {
  if (typeof n === 'string') {
    if (!MARK.test(n)) return n;
    return n.split(MARK).map((part, i) => {
      if (!/^\[\d/.test(part)) return part;
      return part.slice(1, -1).split(',').map((x) => x.trim()).map((k, j) => (
        <button key={`${i}-${j}`} type="button" className="cite" aria-label={t('Source {n}', { n: k })} aria-pressed={open === k} onClick={() => cite(k)}>
          {k}
        </button>
      ));
    });
  }
  if (!isValidElement(n) || n.type === 'code' || n.type === 'pre') return n;
  const el = n as ReactElement<{ children?: ReactNode }>;
  return cloneElement(el, undefined, ...Children.toArray(el.props.children).map((c) => chips(c, cite, open)));
}

const CARET = <span className="caret" aria-hidden="true" />;
// the caret goes at the end of the last paragraph or list item
function withCaret(n: ReactNode): ReactNode {
  if (!isValidElement(n)) return n;
  const el = n as ReactElement<{ children?: ReactNode }>;
  const kids = Children.toArray(el.props.children);
  if (el.type === 'ul' || el.type === 'ol') return cloneElement(el, undefined, ...kids.slice(0, -1), withCaret(kids[kids.length - 1]));
  return cloneElement(el, undefined, ...kids, CARET);
}

export function Md({ text, cite, open, caret }: { text: string; cite: Cite; open?: string | null; caret?: boolean }) {
  const blocks = md(text).map((b) => chips(b, cite, open));
  if (caret) {
    if (blocks.length) blocks[blocks.length - 1] = withCaret(blocks[blocks.length - 1]);
    else blocks.push(CARET);
  }
  return <div className="md" lang={langOf(text)}>{blocks}</div>;
}
