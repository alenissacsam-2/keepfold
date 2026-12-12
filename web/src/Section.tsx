import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { route } from './route';
import { META, type SectionId } from './sections';
import { useStore } from './store';

// One frame for every section: the h1 (tabindex -1, the focus target), the lede, and a body. Until a
// section's screen moves here (wave 3) the body is one placeholder sheet.
export default function Section({ id, children }: { id: SectionId; children?: ReactNode }) {
  const ref = useRef<HTMLElement>(null);
  const seq = useStore(route).focusSeq;
  const seen = useRef(seq);
  // a click on the rail moves focus to the h1 and the section to the top (INVENTORY 2.0)
  useLayoutEffect(() => {
    if (seq === seen.current) return;
    seen.current = seq;
    ref.current?.querySelector('h1')?.focus({ preventScroll: true });
    ref.current?.scrollIntoView({ block: 'start' });
  }, [seq]);
  const m = META[id];
  return (
    <section id={`s-${id}`} ref={ref}>
      <h1 tabIndex={-1}>{m.title}</h1>
      <p className="lede">{m.lede}</p>
      {children ?? (
        <div className="sheet">
          <p>This page moves here in wave 3.</p>
        </div>
      )}
    </section>
  );
}
