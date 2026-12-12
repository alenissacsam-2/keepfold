import { useLayoutEffect, useRef, type FocusEvent } from 'react';
import { Board } from './Board';
import Button from './Button';
import { embedded } from './api';
import { route } from './route';
import { SCREENS } from './screens';
import { useSection } from './lifecycle';
import { META, type SectionId } from './sections';
import { useStore } from './store';

// where keyboard focus was inside the body: by id, a radio by name=value, else aria-label or text, and
// which of the same-named controls (app.js focusKey and put())
const focusKey = (e: Element) => (e.id ? '#' + e.id : e.getAttribute('name') ? `${e.getAttribute('name')}=${(e as HTMLInputElement).value}`
  : e.getAttribute('aria-label') || e.textContent || '');
type Spot = { tag: string; key: string; n: number };

const Loading = () => (
  <>
    {[0, 1].map((i) => (
      <div key={i} className="sheet ph" aria-hidden="true">
        <span className="ph-bar" />
        <span className="ph-bar ph-short" />
      </div>
    ))}
  </>
);

// One frame for every section: the h1 (tabindex -1, the focus target), the lede, and a body. The
// body is the section's screen (screens.ts) under the one lifecycle (lifecycle.ts), or, until the
// screen moves here, one sheet that links to the current app.
export default function Section({ id }: { id: SectionId }) {
  const ref = useRef<HTMLElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const spot = useRef<Spot | null>(null);
  const seq = useStore(route).focusSeq;
  const seen = useRef(seq);
  const screen = embedded() ? undefined : SCREENS[id]; // the snapshot has no server: a screen would ask for one
  const { entry, reload } = useSection(id, !!screen);
  // a click on the rail moves focus to the h1 and the section to the top (INVENTORY 2.0)
  useLayoutEffect(() => {
    if (seq === seen.current) return;
    seen.current = seq;
    ref.current?.querySelector('h1')?.focus({ preventScroll: true });
    ref.current?.scrollIntoView({ block: 'start' });
  }, [seq]);
  // a redraw that dropped the focused control puts focus on its twin, else on the h1
  useLayoutEffect(() => {
    const b = box.current, s = spot.current;
    if (!b || !s || document.activeElement !== document.body) return;
    const found = [...b.querySelectorAll(s.tag)].filter((e) => focusKey(e) === s.key);
    ((found[s.n] ?? found[0] ?? ref.current?.querySelector('h1')) as HTMLElement | null)?.focus({ preventScroll: true });
  }, [entry.data]);
  const keep = (e: FocusEvent<HTMLDivElement>) => {
    const a = e.target as HTMLElement;
    const k = focusKey(a);
    spot.current = { tag: a.tagName, key: k, n: [...e.currentTarget.querySelectorAll(a.tagName)].filter((x) => focusKey(x) === k).indexOf(a) };
  };
  const m = META[id];
  let body;
  if (!screen) {
    body = (
      <div className="sheet">
        <p>This section is not in the new design yet.</p>
        <p><a className="link" href={`/manage#${id}`}>Open it in the current app</a></p>
      </div>
    );
  } else if (entry.error) {
    body = (
      <Board title="Not available" action={<Button onClick={reload}>Try again</Button>}>
        <p className="pad">{entry.error}</p>
      </Board>
    );
  } else {
    body = (
      <div
        ref={box}
        className={'body' + (entry.busy && entry.has ? ' refreshing' : '')}
        aria-busy={entry.busy}
        data-state={entry.has ? 'ready' : 'loading'}
        onFocusCapture={keep}
        onBlurCapture={(e) => {
          if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget as Node)) spot.current = null;
        }}
      >
        {entry.has ? screen(entry.data) : <Loading />}
      </div>
    );
  }
  return (
    <section id={`s-${id}`} ref={ref}>
      <h1 tabIndex={-1}>{m.title}</h1>
      <p className="lede">{m.lede}</p>
      {body}
    </section>
  );
}
