// Motion for code: the numbers behind the CSS motion tokens (shell/tokens.css, KEEPFOLD-PREMIUM-UI 4.1) and the two helpers every moving thing asks.
// tests/test_web_motion.py keeps the numbers here equal to the tokens. Pass `ms` where WAAPI wants milliseconds and EASE.* through cubicBezier().
import { reduced } from './hooks';

/** Easing curves as cubic-bezier control points: out for every enter and state change, inOut for what moves on screen, exit for exits. */
export const EASE = { out: [0.22, 1, 0.36, 1], inOut: [0.65, 0, 0.35, 1], exit: [0.4, 0, 1, 1] } as const;
/** The same curves as CSS strings, for element.animate(). */
export const CSS_EASE = { out: 'cubic-bezier(0.22, 1, 0.36, 1)', inOut: 'cubic-bezier(0.65, 0, 0.35, 1)', exit: 'cubic-bezier(0.4, 0, 1, 1)' } as const;

/** Durations in ms. Exits are about 70% of their enter; only number and kept pass 300. */
export const DUR = {
  press: 120,
  hover: 150,
  popIn: 160,
  popOut: 110,
  sheetIn: 260,
  sheetOut: 180,
  toastIn: 220,
  toastOut: 160,
  page: 160,
  theme: 300,
  number: 450,
  kept: 500,
  reduced: 120,
} as const;

/** Springs for the motion library: the rail lens, a segmented pill and a layout change; a switch thumb; a phone bottom sheet. Bounce never passes .15. */
export const SPRING = {
  lens: { type: 'spring', visualDuration: 0.3, bounce: 0.1 },
  switch: { type: 'spring', visualDuration: 0.25, bounce: 0.15 },
  sheet: { type: 'spring', visualDuration: 0.35, bounce: 0.08 },
} as const;

/** The press scale (--press-scale). */
export const PRESS_SCALE = 0.97;

/** True when the last input was a key (input.ts): keyboard actions never move. */
export const keyInput = () => document.documentElement.dataset.input === 'key';
/** May this thing move? Not under reduced motion and not for a keyboard action; a fade is always allowed. */
export const canMove = () => !reduced() && !keyInput();

type Transition = { finished: Promise<unknown> };
type Vt = { startViewTransition?: (change: () => void) => Transition };
let latest: Transition | null = null;

/**
 * Run a DOM change inside a root view transition: the window cross-fades from the old picture to the new one, in the time shell/tokens.css gives `kind`
 * (html[data-vt] = kind while it runs; "theme" is 300 ms). Without the API the change just happens. The promise resolves when it is over, so a caller can
 * restore what it switched off.
 */
export function swapView(change: () => void, kind: string): Promise<void> {
  const doc = document as Document & Vt;
  const html = document.documentElement;
  if (!doc.startViewTransition) {
    change();
    return new Promise((done) => requestAnimationFrame(() => done()));
  }
  html.dataset.vt = kind;
  const run = doc.startViewTransition(change);
  latest = run;
  return run.finished.then(
    () => undefined,
    () => undefined,
  ).then(() => {
    if (latest === run) delete html.dataset.vt; // a newer transition owns the flag
  });
}
