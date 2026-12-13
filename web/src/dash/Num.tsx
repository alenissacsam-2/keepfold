import { useRef, type ReactNode } from 'react';

// A number that rolls only when its value changes (41 to 42 after a save). The first paint, and every render with the same value, is the
// plain final text; the roll is one CSS keyframe replayed by a new key (scroll.css, behind reduced motion), never a count-up on load.
// Idea: Magic UI Number Ticker, https://magicui.design/docs/components/number-ticker (ours is CSS only: no spring, no injected style).
export default function Num({ value, className, children }: { value: number | string; className?: string; children?: ReactNode }) {
  const prev = useRef(value), seq = useRef(0);
  if (prev.current !== value) { prev.current = value; seq.current += 1; }
  return <span key={seq.current} className={`num-roll${seq.current ? ' num-rolled' : ''}${className ? ' ' + className : ''}`}>{children ?? value}</span>;
}
