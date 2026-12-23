import { useEffect, useRef, useState } from 'react';

/** A number whose digits roll to the new value (the premium pass, 4.4): the Home counts, the readiness gauge, the wrap-up figures. The old digit leaves up
 *  40% of its height and fades, the new one rises the same way, 450 ms ease-out (--dur-number, kit.css). Tabular figures keep every digit's width, so nothing
 *  around it shifts. The first value is drawn at once; reduced motion and a key keep the fade and drop the movement (kit.css). A screen reader hears the
 *  whole number once. `prefix` and `suffix` are drawn with it ("+", "%"). Plain CSS animations: the app bundle carries no motion-library presence, whose
 *  popLayout injects a <style> the app's CSP rule forbids. */
export default function Roll({ value, prefix = '', suffix = '' }: { value: number; prefix?: string; suffix?: string }) {
  const text = prefix + String(value) + suffix;
  return (
    <span className="k-roll" role="img" aria-label={text}>
      {/* keyed from the right, so a new leading digit (9 to 10) does not hand its key to the digits that were there */}
      {[...text].map((ch, i) => <Digit key={text.length - i} ch={ch} />)}
    </span>
  );
}

/** One digit's box: when its character changes, the old one stays a moment to leave while the new one comes in (both in one grid cell). */
function Digit({ ch }: { ch: string }) {
  const [shown, setShown] = useState({ ch, old: null as string | null, n: 0 });
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    setShown((s) => (s.ch === ch ? s : { ch, old: s.ch, n: s.n + 1 }));
  }, [ch]);
  return (
    <span className="k-roll-d" aria-hidden="true">
      {shown.old !== null && <span key={`o${shown.n}`} className="k-roll-out" onAnimationEnd={() => setShown((s) => ({ ...s, old: null }))}>{shown.old}</span>}
      <span key={`i${shown.n}`} className={shown.n ? 'k-roll-in' : undefined}>{shown.ch}</span>
    </span>
  );
}
