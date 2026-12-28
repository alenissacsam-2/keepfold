import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Tile } from '../kit';
import { bump, KeysHelp, open, QueueCtx, ReviewCard, rs, skipped, type CardSpec } from '../cards';
import { t } from '../i18n';
import { app } from '../state';
import { useStore } from '../store';

/* The queue: one focused card at a time with what comes next beside it (under it on a phone). The same view in Needs you and in the
   wrap-up. J and K move, Y N R S answer the focused card (never while typing or while a dialog is open); after an answer the next card
   takes focus at the same place in the line, or the page title when the line is empty. */

export type QItem = {
  id: string; // React key: the card's id
  kind: string; // the small line over the title in the list
  title: string;
  later: string; // the id Later puts in `skipped`
  keys: readonly string[]; // the answer keys the card has (y n r), so the keys line names only those
  node: ReactNode; // the card
};

/** The line in order: what was sent to Later goes last, in the order it was sent. */
export function inOrder(items: QItem[]): QItem[] {
  const sent = [...skipped];
  const first = items.filter((x) => !skipped.has(x.later));
  const last = items.filter((x) => skipped.has(x.later)).sort((a, b) => sent.indexOf(a.later) - sent.indexOf(b.later));
  return [...first, ...last];
}

/** What the list beside the card shows: everything but the focused card, starting after it and wrapping round. */
const upNext = (n: number, at: number): number[] => Array.from({ length: n - 1 }, (_, k) => (at + 1 + k) % n);

const LIST_MAX = 8;
const typing = (el: HTMLElement) => ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) || el.isContentEditable || el.getAttribute('role') === 'radio';

/** J/K move along the line, Y/N/R/S press the card's own button with that shortcut; only when no field, dialog or modifier has the key. */
function queueKey(e: KeyboardEvent, root: HTMLElement | null, at: number, go: (i: number) => void) {
  if (e.ctrlKey || e.metaKey || e.altKey || rs.busy || app.get().gone) return;
  const el = e.target as HTMLElement;
  const k = e.key.toLowerCase();
  if (typing(el) || k.length !== 1 || !'jkynrs'.includes(k) || document.querySelector('.dialog[data-open], dialog[open], [aria-modal="true"]')) return;
  const card = root?.querySelector<HTMLElement>('.rcard');
  if (!card) return;
  const on = card.contains(el);
  if (k === 'j' || k === 'k') {
    e.preventDefault();
    if (on) go(at + (k === 'j' ? 1 : -1));
    else card.focus({ preventScroll: true }); // the first J or K lands on the card
    return;
  }
  const b = on ? card.querySelector<HTMLElement>(`[aria-keyshortcuts="${k.toUpperCase()}"]`) : null;
  if (!b) return;
  e.preventDefault();
  b.click();
}

/** The "1 of 5" counter: counts the page's lead set when `waiting` is given, then says "Can wait". */
function positionText(at: number, n: number, waiting?: number): string {
  if (waiting == null) return t('{at} of {of}', { at: String(at + 1), of: String(n) });
  return at < waiting ? t('{at} of {of}', { at: String(at + 1), of: String(waiting) }) : t('Can wait');
}

/** `waiting`: when the page's lead counts fewer cards than the queue holds (the rest "can wait"), the counter counts the same set. */
export function QueueView({ items: all, heading, compact, empty, waiting }: { items: QItem[]; heading: string; compact?: boolean; empty?: ReactNode; waiting?: number }) {
  useStore(bump);
  const items = inOrder(open(all)); // a card sent to Later draws the line again; an answered one is gone at once
  const root = useRef<HTMLDivElement>(null);
  const [want, setAt] = useState(0);
  const n = items.length;
  const at = Math.max(0, Math.min(want, n - 1));
  const go = (i: number) => {
    rs.focus = true;
    setAt(Math.max(0, Math.min(i, n - 1)));
  };
  // after an answer, a J/K or a click on the list: focus goes to the card (the page title when nothing is left)
  useLayoutEffect(() => {
    if (rs.back) { // an answer failed: its card is back, and it is the one on show
      const i = items.findIndex((x) => x.id === rs.back);
      rs.back = null;
      if (i >= 0 && i !== at) { setAt(i); return; }
    }
    if (!rs.focus) return;
    rs.focus = false;
    const el = n ? root.current?.querySelector<HTMLElement>('.rcard') : document.querySelector<HTMLElement>('main h1');
    el?.focus({ preventScroll: true });
  });
  const last = useRef({ n, go });
  last.current = { n, go };
  useEffect(() => {
    const f = (e: KeyboardEvent) => queueKey(e, root.current, at, last.current.go);
    addEventListener('keydown', f);
    return () => removeEventListener('keydown', f);
  }, [at]);

  if (!n) return <>{empty}</>;
  const next = upNext(n, at);
  const kinds = new Set(next.slice(0, LIST_MAX).map((i) => items[i].kind));
  const shared = kinds.size === 1 ? [...kinds][0] : ''; // one kind for the whole list: said once in the heading, not on every row
  return (
    <div ref={root} className="rq" data-compact={compact || undefined}>
      <div className="rq-main">
        <p className="rq-pos t-label t-raw"><span>{heading}</span><span className="t-data">{positionText(at, n, waiting)}</span></p>
        <QueueCtx.Provider value={n > 1}>
          <div key={items[at].id} className="rq-stage">{items[at].node}</div>
        </QueueCtx.Provider>
        {!compact && <KeysHelp keys={[...items[at].keys, ...(n > 1 ? ['s'] : [])]} moves={n > 1} />}
      </div>
      {!compact && next.length > 0 && (
        <Tile as="section" className="rq-next" aria-labelledby="rq-next-h">
          <h2 id="rq-next-h" className="t-label">{t('Up next')}{shared && <span className="rq-next-kind">{shared}</span>}</h2>
          <ol>
            {next.slice(0, LIST_MAX).map((i) => (
              <li key={items[i].id}>
                <button type="button" className="rq-row" onClick={() => go(i)}>
                  {!shared && <span className="rq-row-k">{items[i].kind}</span>}
                  <span className="rq-row-t">{items[i].title}</span>
                </button>
              </li>
            ))}
          </ol>
          {next.length > LIST_MAX && <p className="rq-more">{t('and {n} more', { n: String(next.length - LIST_MAX) })}</p>}
        </Tile>
      )}
    </div>
  );
}

/** A review card as a line in the queue. */
export const item = (c: CardSpec): QItem => ({ id: c.id, kind: c.kind ?? c.where ?? '', title: c.title, later: c.skip ?? c.id, keys: c.acts.flatMap((a) => (a.key ? [a.key] : [])), node: <ReviewCard c={c} /> });
