import { AnimatePresence } from 'motion/react';
import * as m from 'motion/react-m';
import { useReduced } from '../../hooks';

// A number whose digits roll to the new value (the premium pass, 4.4): the old digit leaves up 40% of its height and fades, the new one rises in
// the same way, 450 ms ease-out. Tabular figures keep every digit's width, so nothing around it shifts. The first value is drawn at once, and
// reduced motion keeps the fade and drops the movement. A screen reader hears the whole number once.
const ROLL = { duration: 0.45, ease: [0.22, 1, 0.36, 1] } as const;

export default function Roll({ value, prefix = '' }: { value: number; prefix?: string }) {
  const reduced = useReduced(), text = prefix + String(value);
  const rise = reduced ? 0 : '40%';
  return (
    <span className="hm-roll" role="img" aria-label={text}>
      {[...text].map((ch, i) => (
        // keyed from the right, so a new leading digit (9 to 10) does not hand its key to the digits that were there
        <span key={text.length - i} className="hm-roll-d" aria-hidden="true">
          <AnimatePresence initial={false} mode="popLayout">
            <m.span key={ch} initial={{ opacity: 0, y: rise }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: reduced ? 0 : '-40%' }} transition={ROLL}>{ch}</m.span>
          </AnimatePresence>
        </span>
      ))}
    </span>
  );
}
