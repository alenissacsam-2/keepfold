import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState, type MutableRefObject, type RefObject } from 'react';
import * as m from 'motion/react-m';
import { Tile } from '../../kit';
import { useReduced } from '../../hooks';

// Live updates that pop (the premium pass, 3.17): while Home is open its data refreshes in place. A tile or a row that arrives fades in
// (a row from 6 px above); the ones around it glide to their new places with a layout animation (translation only, never a stretch).
// What is on the page when Home first draws never animates. Under reduced motion only the fade stays; a key press animates nothing.
// shortcut: this spring and these times stand in for the motion tokens (motion.ts, pmotion's block); swap them for those when that file lands.
const GLIDE = { type: 'spring', visualDuration: 0.3, bounce: 0.1 } as const;
const FADE = { duration: 0.22, ease: [0.22, 1, 0.36, 1] } as const;

// true once Home has drawn its first frame: a tile that mounts after that arrived by a live update
const Settled = createContext<MutableRefObject<boolean>>({ current: false });

/** Wraps the page body: from the first frame on, what mounts is an arrival. `ready` is false while Home holds its first draw (Home.tsx): nothing has drawn yet, so nothing is an arrival. */
export function useSettled(ready = true) {
  const ref = useRef(false);
  useEffect(() => {
    if (!ready) return;
    ref.current = true;
    return () => { ref.current = false; };
  }, [ready]);
  return ref;
}
export const SettledProvider = Settled.Provider;

const byKey = () => document.documentElement.dataset.input === 'key';

/** The motion props of a tile or row: layout glide, and the fade or rise of an arrival. */
export function useArrive(rise = false) {
  const settled = useContext(Settled), reduced = useReduced();
  const arriving = settled.current && !byKey();
  return {
    layout: reduced ? false : ('position' as const),
    initial: arriving ? { opacity: 0, y: reduced || !rise ? 0 : -6 } : false,
    animate: { opacity: 1, y: 0 },
    transition: { layout: GLIDE, opacity: FADE, y: { duration: 0.22, ease: FADE.ease } },
  };
}

/** The ids that arrived after Home first drew (the kept moment: a one-time ember ring on the row just added, home.css). What is on the page at the first draw, and
 *  what arrives after a key press, is never in it. A row keeps its place in the set, but the ring is a CSS animation that runs once, when the row mounts. */
export function useFresh(ids: string[]): ReadonlySet<string> {
  const settled = useContext(Settled), seen = useRef<Set<string> | null>(null), [fresh, setFresh] = useState<ReadonlySet<string>>(new Set());
  useEffect(() => {
    if (seen.current === null) { seen.current = new Set(ids); return; }
    const added = ids.filter((id) => !seen.current!.has(id));
    for (const id of added) seen.current.add(id);
    if (!added.length || !settled.current || byKey()) return;
    setFresh((f) => new Set([...f, ...added]));
    const ring = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--dur-kept')) || 500; // not cleared on a re-run: the ids must be forgotten
    setTimeout(() => setFresh((f) => new Set([...f].filter((id) => !added.includes(id)))), ring + 50); // the ring has played: drop the flag, so a re-mount plays nothing
  }, [ids.join('\n')]); // `ids` is a new array every render: its content is the dependency
  return fresh;
}

// The first open of a launch (the premium pass, hcrit 14): the page is seen once a day, so it gets its one moment. The tiles fade and rise 8 px, 40 ms apart (six at most,
// home.css, #home[data-arrive]), and the Due and brain counts roll up from 0. Once per launch (a module flag, no storage): coming back through the rail, a key press and a
// later live arrival play nothing of it. Reduced motion keeps the fade and drops the rise (home.css; Roll's own css for the digits).
let unseen = true, launching = false;
const LAUNCH_MS = 800;

/** True for the first Home body of a launch, and only when no key started it; it marks `home` (the page's root) so the tiles' arrival runs, and clears the mark when it is over. */
export function useLaunch(home: RefObject<HTMLElement | null>, ready = true): boolean {
  const [on] = useState(() => {
    if (!unseen) return false;
    unseen = false;
    launching = !byKey();
    return launching;
  });
  useLayoutEffect(() => {
    const el = home.current;
    if (!on || !ready || !el) return;
    el.querySelectorAll<HTMLElement>('#home > :is(.hm-needs-fold, .hm-start), #home > :is(.hm-bento, .hm-tail) > *').forEach((tile, i) => tile.style.setProperty('--hm-i', String(Math.min(i, 5))));
    el.setAttribute('data-arrive', '');
    const end = setTimeout(() => { el.removeAttribute('data-arrive'); launching = false; }, LAUNCH_MS);
    return () => { clearTimeout(end); el.removeAttribute('data-arrive'); launching = false; };
  }, [on, ready, home]);
  return on;
}

/** A count that rolls up from 0 on the launch's first draw (Roll draws the change), and is the real count at every other time. */
export function useLaunchCount(n: number): number {
  const [start] = useState(launching);
  const [rolled, setRolled] = useState(!start);
  useEffect(() => {
    if (rolled) return;
    const id = setTimeout(() => setRolled(true), 160); // after the tiles have begun to arrive
    return () => clearTimeout(id);
  }, [rolled]);
  return rolled ? n : 0;
}

export const MTile = m.create(Tile);
export const MLi = m.li;
export const MDiv = m.div;
