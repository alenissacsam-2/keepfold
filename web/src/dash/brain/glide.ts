import { useEffect, useLayoutEffect, useRef, type RefObject } from 'react';
import { CSS_EASE, canMove } from '../../motion';

// A control that a click moved glides to its new place (FLIP): after each render the controls marked data-glide are measured, and one that is not
// where it was last time is played from the old place to its new one, by WAAPI and `transform` only. The layout itself jumps at once (nothing animates
// layout); only the picture glides. A key or reduced motion (canMove) leaves the jump. A glide that is still running starts the next one from where
// the control is drawn, so a second click never snaps it back first. Only a render that follows the person's own press (within a second) glides: a layout that
// moved by itself (fonts arriving, data loading, the window resizing) just lands, so nothing slides on load.
const GLIDE_MS = 260, SINCE_INPUT = 1000;
let lastPress = -Infinity;
addEventListener('pointerdown', () => { lastPress = performance.now(); }, true);
addEventListener('keydown', () => { lastPress = performance.now(); }, true);
type Spot = { x: number; y: number };

const spot = (el: HTMLElement): Spot | null => {
  if (!el.offsetWidth) return null; // not shown (another page, a hidden stage): there is no place to glide from
  const r = el.getBoundingClientRect();
  return { x: r.left, y: r.top };
};

/** Glide every `[data-glide="key"]` inside `root` that a render moved. The key names a control across renders. */
export function useGlide(root: RefObject<HTMLElement | null>) {
  const seen = useRef(new Map<string, Spot>()); // where each control stood after the last render (layout, no transform)
  const flying = useRef(new Map<string, Animation>());
  useLayoutEffect(() => {
    const box = root.current;
    if (!box) return;
    const els = [...box.querySelectorAll<HTMLElement>('[data-glide]')];
    const drawn = new Map(els.map((e) => [e.dataset.glide!, spot(e)])); // with a glide in flight: where it is drawn right now
    const was = new Set(flying.current.keys());
    for (const a of flying.current.values()) a.cancel();
    flying.current.clear();
    const move = canMove() && performance.now() - lastPress < SINCE_INPUT, next = new Map<string, Spot>();
    for (const e of els) {
      const k = e.dataset.glide!, to = spot(e);
      if (!to) continue;
      next.set(k, to);
      const from = was.has(k) ? drawn.get(k) : seen.current.get(k);
      if (!from || !move || (Math.abs(from.x - to.x) < 0.5 && Math.abs(from.y - to.y) < 0.5)) continue;
      const a = e.animate({ transform: [`translate(${from.x - to.x}px, ${from.y - to.y}px)`, 'none'] }, { duration: GLIDE_MS, easing: CSS_EASE.out });
      flying.current.set(k, a);
      void a.finished.then(() => { if (flying.current.get(k) === a) flying.current.delete(k); }, () => {});
    }
    seen.current = next;
  });
  // the window or the sidebar changed the page's size: the controls moved on their own, so the next render must not glide them from the old place
  useEffect(() => {
    const box = root.current;
    if (!box) return;
    const refresh = () => {
      for (const a of flying.current.values()) a.cancel();
      flying.current.clear();
      const next = new Map<string, Spot>();
      for (const e of box.querySelectorAll<HTMLElement>('[data-glide]')) { const s = spot(e); if (s) next.set(e.dataset.glide!, s); }
      seen.current = next;
    };
    let width = box.offsetWidth;
    const ro = new ResizeObserver(() => { if (box.offsetWidth !== width) { width = box.offsetWidth; refresh(); } }); // a change of height is a wrapped row, which a render may glide
    ro.observe(box);
    addEventListener('resize', refresh);
    return () => { ro.disconnect(); removeEventListener('resize', refresh); };
  }, [root]);
}
