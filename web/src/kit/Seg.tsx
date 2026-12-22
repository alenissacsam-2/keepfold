import { useId, useRef, type KeyboardEvent } from 'react';
import * as m from 'motion/react-m';
import { SPRING, canMove } from '../motion';

type Item = { id: string; label: string };
const STEP: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };

/** The pill behind the chosen option of a Seg or Tabs: one element per group that glides between buttons (layoutId, spring `lens`). A key moves it with no glide. */
export const SegPill = ({ group }: { group: string }) => <m.span layoutId={group} className="k-seg-pill" style={{ borderRadius: 16 }} aria-hidden="true" transition={canMove() ? SPRING.lens : { duration: 0 }} />;

/** A segmented control: one choice of two to four, applied at once, a radio group (arrows move and choose, Home and End jump, the chosen one is the only tab stop). */
export default function Seg({ items, value, onChange, label, id }: { items: Item[]; value: string; onChange: (id: string) => void; label: string; id?: string }) {
  const box = useRef<HTMLDivElement>(null);
  const group = useId();
  const move = (e: KeyboardEvent, i: number) => {
    const step = STEP[e.key];
    const to = e.key === 'Home' ? items[0] : e.key === 'End' ? items[items.length - 1] : step ? items[(i + step + items.length) % items.length] : undefined;
    if (!to) return;
    e.preventDefault();
    onChange(to.id);
    box.current?.querySelector<HTMLElement>(`[data-id="${to.id}"]`)?.focus();
  };
  return (
    <div ref={box} id={id} className="k-seg" role="radiogroup" aria-label={label}>
      {items.map((it, i) => (
        <button key={it.id} type="button" role="radio" aria-checked={it.id === value} tabIndex={it.id === value ? 0 : -1} data-id={it.id} data-sound="tap"
          onClick={() => onChange(it.id)} onKeyDown={(e) => move(e, i)}>
          {it.id === value && <SegPill group={group} />}
          <span className="k-seg-t">{it.label}</span>
        </button>
      ))}
    </div>
  );
}
