import { useRef, type KeyboardEvent } from 'react';

type Item = { id: string; label: string };

/** A segmented pill: one choice of a few, a radio group (arrows move, the chosen one is the only tab stop). */
export default function Seg({ items, value, onChange, label }: { items: Item[]; value: string; onChange: (id: string) => void; label: string }) {
  const box = useRef<HTMLDivElement>(null);
  const move = (e: KeyboardEvent, i: number) => {
    const d = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const to = items[(i + d + items.length) % items.length];
    onChange(to.id);
    box.current?.querySelector<HTMLElement>(`[data-id="${to.id}"]`)?.focus();
  };
  return (
    <div ref={box} className="k-seg" role="radiogroup" aria-label={label}>
      {items.map((it, i) => (
        <button key={it.id} type="button" role="radio" aria-checked={it.id === value} tabIndex={it.id === value ? 0 : -1} data-id={it.id} data-sound="tap"
          onClick={() => onChange(it.id)} onKeyDown={(e) => move(e, i)}>{it.label}</button>
      ))}
    </div>
  );
}
