// A panel that grows out of the control that opened it and goes back into it (the sidebar's search pill to the palette; the macOS dock and Spotlight).
// Transform and opacity only, run by WAAPI: the panel starts at the control's rect (translate plus scaleX and scaleY, origin top left), and the spring
// settles it into its own place. The width leads and the height lags, so it squishes a little on the way; each axis is critically damped, so nothing
// overshoots. The contents fade in late, so the text is never seen scaled. Closing runs back into the control, shorter than the way out (the contents leave in the first 70 ms, while the box has barely begun to shrink).
// A key or reduced motion gives nothing here (canMove): the caller's CSS fade is all there is. CSS must set `transform-origin: 0 0` on [data-morph].
import { CSS_EASE, DUR, canMove } from './motion';

/** How fast each part of the open spring settles, in rad/s: width first, then the move, then height (about 200, 240 and 280 ms to within half a percent). */
const OMEGA = { x: 37, move: 31, y: 26.4 } as const;
const STEPS = 18;
/** A full-width phone sheet has no pill to grow from: it only fades. */
const FULL = 0.9;

/** A critically damped spring from 0 to 1 at `t` seconds: no overshoot, no bounce. */
const settle = (t: number, w: number) => 1 - (1 + w * t) * Math.exp(-w * t);

type Pair = { from: DOMRect; box: DOMRect };

/** The two rects, or null when the panel should only fade (no key, no reduced motion, a control that is still on screen, a panel that is not full width). */
function measure(box: HTMLElement, from: HTMLElement | null): Pair | null {
  if (!canMove() || !from?.isConnected) return null;
  const f = from.getBoundingClientRect(), p = box.getBoundingClientRect();
  if (!f.width || !f.height || !p.width || !p.height || p.width > innerWidth * FULL) return null;
  return { from: f, box: p };
}

const pose = ({ from: f, box: p }: Pair, k: { x: number; y: number; move: number }) =>
  `translate(${(f.left - p.left) * k.move}px, ${(f.top - p.top) * k.move}px) scale(${1 + (f.width / p.width - 1) * k.x}, ${1 + (f.height / p.height - 1) * k.y})`;

/** The panel's children except the visually hidden title: what fades in late and out early. */
const contents = (box: HTMLElement) => [...box.children].filter((c): c is HTMLElement => c instanceof HTMLElement && !c.classList.contains('visually-hidden'));

/** Open `box` out of `from`. Returns whether it moved; when false the caller's CSS fade runs (the mark is removed). Call when the box mounts. */
export function morphOpen(box: HTMLElement, from: HTMLElement | null): boolean {
  box.dataset.morph = ''; // CSS: no transition on the box, no scale from the starting style, and the box is measured without them
  const pair = measure(box, from);
  if (!pair) { delete box.dataset.morph; return false; }
  const ms = DUR.sheetIn + 20, frames: Keyframe[] = [];
  for (let i = 0; i <= STEPS; i++) {
    const t = (i / STEPS) * (ms / 1000), s = i / STEPS;
    const last = i === STEPS;
    frames.push({
      transform: last ? 'none' : pose(pair, { x: 1 - settle(t, OMEGA.x), y: 1 - settle(t, OMEGA.y), move: 1 - settle(t, OMEGA.move) }),
      opacity: Math.min(1, s / 0.2), // the pill becomes the panel in the first fifth: a blank panel the size of the pill, then it grows
    });
  }
  box.animate(frames, { duration: ms, easing: 'linear' });
  for (const c of contents(box)) c.animate({ opacity: [0, 1] }, { duration: 140, delay: 110, easing: CSS_EASE.out, fill: 'backwards' });
  return true;
}

/** Close `box` back into `from`: the contents fade first, the panel shrinks into the control and fades out at the end. The animation holds its last frame, so the
 *  panel stays put until Base UI unmounts it when the animation ends. Returns false (CSS fade) for a key or reduced motion, or when the box was not opened by a morph. */
export function morphClose(box: HTMLElement, from: HTMLElement | null): boolean {
  if (!('morph' in box.dataset)) return false;
  box.getAnimations().forEach((a) => a.cancel()); // closed in the middle of opening: it starts from where the box rests, not from the old frame
  const pair = measure(box, from);
  if (!pair) { delete box.dataset.morph; return false; }
  const home = pose(pair, { x: 1, y: 1, move: 1 }); // the control's own rect
  box.animate(
    [{ transform: 'none', opacity: 1, easing: CSS_EASE.inOut }, { transform: home, opacity: 1, offset: 0.75, easing: 'linear' }, { transform: home, opacity: 0 }],
    { duration: DUR.sheetOut, fill: 'forwards' },
  );
  for (const c of contents(box)) c.animate({ opacity: [1, 0] }, { duration: 70, easing: 'linear', fill: 'forwards' });
  return true;
}
