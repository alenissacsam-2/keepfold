import { AnimatePresence } from 'motion/react';
import * as m from 'motion/react-m';
import { useReduced } from '../hooks';
import { DUR, EASE, keyInput } from '../motion';

/** A number whose digits roll to the new value (the premium pass, 4.4): the Home counts, the readiness gauge, the wrap-up figures. The old digit leaves up
 *  40% of its height and fades, the new one rises the same way, 450 ms ease-out (--dur-number). Tabular figures keep every digit's width, so nothing around
 *  it shifts. The first value is drawn at once; reduced motion keeps the fade and drops the movement. A screen reader hears the whole number once.
 *  `prefix` and `suffix` are drawn with it ("+", "%"). */
const ROLL = { duration: DUR.number / 1000, ease: EASE.out } as const;

export default function Roll({ value, prefix = '', suffix = '' }: { value: number; prefix?: string; suffix?: string }) {
  const reduced = useReduced(), text = prefix + String(value) + suffix;
  const rise = reduced || keyInput() ? 0 : '40%';
  return (
    <span className="k-roll" role="img" aria-label={text}>
      {[...text].map((ch, i) => (
        // keyed from the right, so a new leading digit (9 to 10) does not hand its key to the digits that were there
        <span key={text.length - i} className="k-roll-d" aria-hidden="true">
          <AnimatePresence initial={false} mode="popLayout">
            <m.span key={ch} initial={{ opacity: 0, y: rise }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: rise ? '-40%' : 0 }} transition={ROLL}>{ch}</m.span>
          </AnimatePresence>
        </span>
      ))}
    </span>
  );
}
