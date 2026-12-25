// Motion for code: the numbers behind the CSS motion tokens (shell/tokens.css, KEEPFOLD-PREMIUM-UI 4.1) and the two helpers every moving thing asks.
// tests/test_web_motion.py keeps the numbers here equal to the tokens. Pass `ms` where WAAPI wants milliseconds and EASE.* through cubicBezier().
import { reduced } from './hooks';

/** Easing curves as cubic-bezier control points: out for every enter and state change, inOut for what moves on screen, exit for exits. */
export const EASE = { out: [0.22, 1, 0.36, 1], inOut: [0.65, 0, 0.35, 1], exit: [0.4, 0, 1, 1] } as const;
/** The same curves as CSS strings, for element.animate(). */
export const CSS_EASE = { out: 'cubic-bezier(0.22, 1, 0.36, 1)', inOut: 'cubic-bezier(0.65, 0, 0.35, 1)', exit: 'cubic-bezier(0.4, 0, 1, 1)' } as const;

/** Durations in ms. Exits are about 70% of their enter; only number, roll and kept pass 300. */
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
  wash: 650,
  number: 450,
  roll: 1200,
  kept: 500,
  reduced: 120,
} as const;

/** Springs for the motion library: the rail lens, a segmented pill and a layout change; a switch thumb; a phone bottom sheet. Bounce never passes .15. */
export const SPRING = {
  lens: { type: 'spring', visualDuration: 0.3, bounce: 0.1 },
  switch: { type: 'spring', visualDuration: 0.25, bounce: 0.15 },
  sheet: { type: 'spring', visualDuration: 0.35, bounce: 0.08 },
} as const;

/** The press scale (--press-scale): kept as the code mirror of the CSS token (test_web_motion checks the two agree). */
export const PRESS_SCALE = 0.97;

/** True when the last input was a key (input.ts): keyboard actions never move. */
export const keyInput = () => document.documentElement.dataset.input === 'key';
/** May this thing move? Not under reduced motion and not for a keyboard action; a fade is always allowed. */
export const canMove = () => !reduced() && !keyInput();

type Transition = { finished: Promise<unknown>; ready: Promise<unknown> };
type Vt = { startViewTransition?: (change: () => void) => Transition };
let latest: Transition | null = null;
let taken = false; // the latest transition has taken its new picture (its pseudo-elements are up)

/** Where a wash spreads from, in viewport pixels. */
export type Origin = { x: number; y: number };
/** The part of the wash mask that is solid (shell/tokens.css, "the wash"): the mask is sized so this much covers the farthest corner at the end. */
const WASH_SOLID = 0.55;

/** The wash mask's full radius from `from`: its solid part reaches the farthest corner of the viewport at the end. */
const washRadius = (from: Origin) => Math.max(...[0, innerWidth].flatMap((x) => [0, innerHeight].map((y) => Math.hypot(x - from.x, y - from.y)))) / WASH_SOLID;

/** Spread the new picture over the old one from `from`: the root's new snapshot is masked by a soft radial gradient (tokens.css) that grows from nothing until its solid part covers the viewport. fill: the last frame holds until the transition ends (without it the mask falls back to empty for a frame and the old theme shows). */
function wash(from: Origin): Animation {
  const r = washRadius(from);
  return document.documentElement.animate(
    { maskSize: ['0px 0px', `${2 * r}px ${2 * r}px`], maskPosition: [`${from.x}px ${from.y}px`, `${from.x - r}px ${from.y - r}px`] },
    { duration: DUR.wash, easing: CSS_EASE.inOut, fill: 'forwards', pseudoElement: '::view-transition-new(root)' },
  );
}

/** The ms into the wash at which its eased radius first reaches `part` (0 to 1) of its full size: EASE.inOut sampled along its curve. */
function washAt(part: number): number {
  const [x1, y1, x2, y2] = EASE.inOut;
  const at = (s: number, a: number, b: number) => 3 * a * s * (1 - s) ** 2 + 3 * b * s * s * (1 - s) + s ** 3;
  for (let i = 0; i <= 100; i++) if (at(i / 100, y1, y2) >= part) return at(i / 100, x1, x2) * DUR.wash;
  return DUR.wash;
}

/** When a theme change crosses the window's own caption bar (the native title bar just above the page): [ms from now, ms it takes]. A wash from `from`
 *  reaches the top edge when its soft rim touches the nearest point and covers it when its solid part passes the farther top corner; a plain fade
 *  (a key, reduced motion, no origin) takes its own time from the start. solar.ts hands these to the app, which fades the caption to match. */
export function captionTiming(from?: Origin): [number, number] {
  if (!from || !canMove()) return [0, reduced() ? DUR.reduced : DUR.theme];
  const r = washRadius(from), down = from.y + 16; // the caption's middle, about 16 px above the page
  const near = washAt(down / r), far = washAt(Math.max(Math.hypot(from.x, down), Math.hypot(innerWidth - from.x, down)) / (WASH_SOLID * r));
  return [Math.round(near), Math.round(Math.max(DUR.press, far - near))];
}

/**
 * Run a DOM change inside a root view transition: the window cross-fades from the old picture to the new one, in the time shell/tokens.css gives `kind`
 * (html[data-vt] = kind while it runs; "theme" is 300 ms). A theme change that has an `origin` and may move (no key, no reduced motion) is a wash instead:
 * a soft radial gradient spreads from the origin over DUR.wash (650 ms) (html[data-wash], wash() above). Without the API the change just happens. The promise
 * resolves when it is over, so a caller can restore what it switched off.
 */
export function swapView(change: () => void, kind: string, origin?: Origin): Promise<void> {
  const doc = document as Document & Vt;
  const html = document.documentElement;
  if (!doc.startViewTransition) {
    change();
    return new Promise((done) => requestAnimationFrame(() => done()));
  }
  const from = kind === 'theme' && canMove() ? origin : undefined;
  html.dataset.vt = kind;
  if (from) html.dataset.wash = '';
  else delete html.dataset.wash;
  const run = doc.startViewTransition(change);
  latest = run;
  taken = false;
  void run.ready.then(() => { if (latest === run) taken = true; }, () => {});
  let spread: Animation | undefined;
  if (from) void run.ready.then(() => { spread = wash(from); }, () => {});
  return run.finished.then(
    () => undefined,
    () => undefined,
  ).then(() => {
    spread?.cancel(); // its last frame was held to the end; left alive it would apply to the next transition's picture too
    if (latest === run) { // a newer transition owns the flags
      delete html.dataset.vt;
      delete html.dataset.wash;
    }
  });
}

/** A dock that mounts while a change of place is still running, after its new picture was taken (the Chat composer loads late, so the transition never held it), is
 *  hidden under that transition and would pop in at its end: it comes in then instead, with the fade and the 8 px rise the other docks have (shell.css). */
export function arriveAfterSwap(el: HTMLElement | null) {
  if (!el || !latest || !taken || document.documentElement.dataset.vt !== 'screen' || !canMove()) return;
  const arrive = () => el.animate({ opacity: [0, 1], transform: ['translateY(8px)', 'none'] }, { duration: 240, easing: CSS_EASE.out, fill: 'backwards' });
  void latest.finished.then(arrive, arrive);
}
