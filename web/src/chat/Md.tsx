import { Fragment, type ReactNode } from 'react';

/* Chat's markdown (app.js md()/inline(), INVENTORY R3 "Untrusted text"): paragraphs, "- " and "1."
   lists, **bold**, `code` and [n] citation chips. Everything else is a text node: never HTML, a link
   or an image. A caret (streaming) goes inside the last paragraph or list item. */
export type Cite = (n: string) => void;

function inline(text: string, cite: Cite, open?: string | null): ReactNode[] {
  const out: ReactNode[] = [];
  String(text).split(/(\*\*[^*\n]+\*\*|`[^`\n]+`|\[\d+(?:\s*,\s*\d+)*\])/).forEach((part, i) => {
    if (!part) return;
    if (part.startsWith('**') && part.length > 4) out.push(<strong key={i}>{part.slice(2, -2)}</strong>);
    else if (part.startsWith('`') && part.length > 2) out.push(<code key={i}>{part.slice(1, -1)}</code>);
    else if (/^\[\d/.test(part)) {
      part.slice(1, -1).split(',').map((x) => x.trim()).forEach((n, j) => {
        out.push(
          <button key={`${i}-${j}`} type="button" className="cite" aria-label={`Source ${n}`} aria-pressed={open === n} onClick={() => cite(n)}>
            {n}
          </button>,
        );
      });
    } else out.push(part);
  });
  return out;
}

type Block = { k: 'p' | 'ul' | 'ol'; lines: string[] };

export function Md({ text, cite, open, caret }: { text: string; cite: Cite; open?: string | null; caret?: boolean }) {
  const blocks: Block[] = [];
  let cur: Block | null = null;
  for (const l of String(text).split('\n')) {
    const k = !l.trim() ? '' : /^\s*[-*•]\s+/.test(l) ? 'ul' : /^\s*\d+[.)]\s+/.test(l) ? 'ol' : 'p';
    if (!k) {
      cur = null;
      continue;
    }
    if (!cur || cur.k !== k) blocks.push((cur = { k, lines: [] }));
    cur.lines.push(l);
  }
  const tail = caret ? <span className="caret" aria-hidden="true" /> : null;
  const last = blocks.length - 1;
  return (
    <div className="md">
      {blocks.map((b, i) => {
        const c = i === last ? tail : null;
        if (b.k === 'p') {
          return (
            <p key={i}>
              {b.lines.map((l, j) => (
                <Fragment key={j}>
                  {j > 0 && <br />}
                  {inline(l, cite, open)}
                </Fragment>
              ))}
              {c}
            </p>
          );
        }
        const L = b.k;
        return (
          <L key={i}>
            {b.lines.map((l, j) => (
              <li key={j}>
                {inline(l.replace(/^\s*(?:[-*•]|\d+[.)])\s+/, ''), cite, open)}
                {j === b.lines.length - 1 ? c : null}
              </li>
            ))}
          </L>
        );
      })}
      {!blocks.length && tail}
    </div>
  );
}
