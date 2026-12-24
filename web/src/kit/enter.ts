import { useLayoutEffect, useRef, useState, useSyncExternalStore, type RefObject } from 'react';
import { reduced } from '../hooks';
import { keyInput } from '../motion';
import { createStore } from '../store';

// A page coming on screen (the one document keeps Home, Brain, Study and the app pages mounted, so a return to a page remounts nothing). App.tsx calls markEntry()
// whenever the page on screen changes, the first draw included. Whatever counts or sweeps (Roll, Ring, the Study gauge) listens through useEntered and plays once
// for that entry, from its own start; while the person stays on the page only a real change moves a number, as before.
const entries = createStore({ n: 0 });
export const markEntry = () => entries.set({ n: entries.get().n + 1 });

const SETTLE_MS = 120; // an entry that lands in the same commit as a mount already played: it is not played twice

/** True when the computer asks for less motion or the app's own Motion setting is off (prefs.css): a number then fades in and nothing moves. */
export const still = () => reduced() || document.documentElement.dataset.motion === 'off';

/** 0 while the thing has not been entered; a number that grows by one each time it comes on screen: the thing keys its moving parts on it to start them again.
 *  It plays when the thing mounts on a visible page (a first load) and on every later entry of a page that holds it; never for a key press, and not while the thing is
 *  on a page that is hidden. `ref` is the thing's own element: hidden is told by its having no box. */
export function useEntered(ref: RefObject<Element | null>): number {
  const seen = useSyncExternalStore(entries.sub, () => entries.get().n);
  const [n, setN] = useState(0), at = useRef(-Infinity), first = useRef(true);
  useLayoutEffect(() => {
    const mount = first.current;
    first.current = false;
    if (keyInput() || !ref.current || !ref.current.getClientRects().length) return;
    const now = performance.now();
    if (!mount && now - at.current < SETTLE_MS) return;
    at.current = now;
    setN((k) => k + 1);
  }, [seen]);
  return n;
}
