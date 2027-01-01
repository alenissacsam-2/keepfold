import { useEffect, useRef, useState } from 'react';
import { onAnimationDone } from './animDone';
import { still, useEntered } from './enter';

/** A number whose digits roll to the new value (the premium pass, 4.4): the Home counts, the readiness gauge, the wrap-up figures. The old digit leaves up
 *  40% of its height and fades, the new one rises the same way, 450 ms ease-out (--dur-number, kit.css). Tabular figures keep every digit's width, so nothing
 *  around it shifts. When its page comes on screen (the first load and every return, enter.ts) each digit rolls once up from 0, the units first (80 ms a place after a 160 ms wait
 *  for the tile, 1.2 s a digit, --dur-roll); after that only a real change rolls. Reduced motion and a key keep the fade and drop the movement (kit.css). A screen reader hears the
 *  whole number once. `prefix` and `suffix` are drawn with it ("+", "%"). Plain CSS animations: the app bundle carries no motion-library presence, whose
 *  popLayout injects a <style> the app's CSP rule forbids. */
export default function Roll({ value, prefix = '', suffix = '' }: { value: number; prefix?: string; suffix?: string }) {
  const text = prefix + String(value) + suffix;
  const box = useRef<HTMLSpanElement>(null), entered = useEntered(box);
  return (
    <span ref={box} className="k-roll" role="img" aria-label={text}>
      {/* keyed from the right, so a new leading digit (9 to 10) does not hand its key to the digits that were there; a new entry remounts them all */}
      {[...text].map((ch, i) => <Digit key={`${entered}:${text.length - i}`} ch={ch} from0={entered > 0} place={text.length - 1 - i} />)}
    </span>
  );
}

/** One digit's box: when its character changes, the old one stays a moment to leave while the new one comes in (both in one grid cell). On an entry it starts
 *  as if it had changed from 0 (a zero has nothing to roll from; a still page fades the digit in instead). */
function Digit({ ch, from0, place }: { ch: string; from0: boolean; place: number }) {
  const [shown, setShown] = useState(() => {
    const rolls = from0 && /[1-9]/.test(ch);
    return { ch, old: rolls && !still() ? '0' : (null as string | null), n: rolls ? 1 : 0, entry: from0 };
  });
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    setShown((s) => (s.ch === ch ? s : { ch, old: s.ch, n: s.n + 1, entry: false }));
  }, [ch]);
  return (
    <span className="k-roll-d" aria-hidden="true" data-entry={shown.entry || undefined} style={shown.entry ? { ['--rp' as string]: Math.min(place, 3) } : undefined}>
      {shown.old !== null && <span key={`o${shown.n}`} className="k-roll-out" ref={(el) => (el ? onAnimationDone(el, () => setShown((s) => ({ ...s, old: null }))) : undefined)}>{shown.old}</span>}
      <span key={`i${shown.n}`} className={shown.n ? 'k-roll-in' : undefined}>{shown.ch}</span>
    </span>
  );
}
