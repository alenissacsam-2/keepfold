import { flash } from './eyes';
import { still } from './kit/enter';

// The cold launch (P2-053): once per app launch, never on a change of page. The surface unfolds, the mascot wakes, the Home tiles cascade (pageEntry.ts) and the
// dock arrives last. It is all CSS on html[data-launch] (launch.css), 650 to 850 ms in all; nothing here holds input back. Home, Brain and Chat are separate
// documents, so "once" is kept in sessionStorage: it lives as long as the window, which is one launch of the app. A window brought back from the tray plays a
// 180 ms fade and scale only; reduced motion (and the Motion setting off) is a 150 ms fade with no movement.
const SEEN = 'keepfold-launched';
const WAKE_MS = 120;
const LAUNCH_MS = 900; // the dock lands at about 740 ms
const RESTORE_MS = 200;
/** The cascade of the Home tiles in a launch, in ms from the launch's start: the surface is a third unfolded when the first one starts. */
export const LAUNCH_TILES = { steps: [150, 190, 220, 245, 265, 280], rise: 260 } as const;

const html = () => document.documentElement;
/** True while the cold launch plays (not the tray restore, not the reduced fade). */
export const launching = () => html().dataset.launch === 'cold';

let timer = 0, frame = 0;
function play(kind: 'cold' | 'still' | 'restore', ms: number) {
  cancelAnimationFrame(frame);
  clearTimeout(timer);
  html().dataset.launch = kind;
  // the clock starts at the first frame, so a slow first draw does not use it up before anything has moved
  frame = requestAnimationFrame(() => { timer = window.setTimeout(() => delete html().dataset.launch, ms); });
}

/** Is the window one the person has already seen open? A blocked store counts as no: the launch then plays once per document. */
function seen(): boolean {
  try {
    if (sessionStorage.getItem(SEEN)) return true;
    sessionStorage.setItem(SEEN, '1');
  } catch {
    /* storage off */
  }
  return false;
}

let armed = false;
/** The desktop window came back from the tray: the page shows again after it was hidden. A browser tab is not a window and keeps still. */
function watchRestore() {
  if (armed) return;
  armed = true;
  document.addEventListener('visibilitychange', () => {
    if (document.hidden || !('pywebview' in window)) return;
    play(still() ? 'still' : 'restore', still() ? 170 : RESTORE_MS);
  });
}

/** Called just before the first page is drawn (firstpaint.ts): the launch starts when there is something to show, so the wait for the first data is never part of it. */
export function beginLaunch() {
  const h = location.hash;
  if (h.startsWith('#mascot') || h === '#md') return; // the story pages are not the app
  watchRestore();
  if (seen()) return;
  if (still()) return play('still', 170);
  play('cold', LAUNCH_MS);
  window.setTimeout(() => flash('wake', 700), WAKE_MS);
}
