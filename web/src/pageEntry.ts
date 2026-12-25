import { markEntry, still } from './kit/enter';
import { LAUNCH_TILES, launching } from './launch';
import { keyInput } from './motion';

// A page coming on screen (the one document keeps its pages mounted, App.tsx): the numbers and the rings listen to markEntry (kit/enter.ts); the page's main tiles
// get a short fade and a rise of 8 px, one after another, here. Once per entry: the marks are gone 380 ms later, so scrolling or a redraw replays nothing. Only the
// pages seen again and again by the person who is looking at them (Home, Study, the Brain's list, the wrap-up) are on the list; forms and settings stay instant.
// A key press moves nothing; a still page (reduced motion, or the Motion setting off) gets the fade alone, all at once (kit.css, [data-in]).
const TILES: Record<string, string> = {
  'dash:home': '#home > :is(.hm-needs-fold, .hm-start), #home > :is(.hm-bento, .hm-tail) > *',
  'dash:study': '#view-study .dash > section, #view-study .dash > .st4-cross > *',
  'dash:brain': '#brain-stage[data-view="list"] .bk-list > *, #brain-stage:not([data-view="list"]) .bk-rails',
  'app:tonight': '#s-tonight .wu > :not(.wu-cols), #s-tonight .wu-cols > *',
};
const STEPS = [0, 40, 95, 130, 180]; // ms: uneven gaps of 30 to 55, so the tiles do not tick like a metronome; the sixth tile on arrives with the fifth
const RISE_MS = 200; // kit.css k-arrive
const WAIT_FRAMES = 90; // a page entered before its data is in (a first load) is looked at again for about 1.5 s

let frame = 0, timer = 0, marked: HTMLElement[] = [];
const clear = () => { for (const el of marked) { el.removeAttribute('data-in'); el.style.removeProperty('--ed'); } marked = []; };

/** The page `key` ('dash:home', 'app:tonight', ...) is on screen now: tell the counters, then stagger its tiles in. */
export function enterPage(key: string) {
  cancelAnimationFrame(frame);
  clearTimeout(timer);
  clear();
  markEntry();
  const find = TILES[key];
  const steps = launching() ? LAUNCH_TILES.steps : STEPS, rise = launching() ? LAUNCH_TILES.rise : RISE_MS; // the first draw of a launch has its own cascade (launch.css)
  if (!find || keyInput()) return;
  let tries = 0;
  const go = () => {
    const tiles = [...document.querySelectorAll<HTMLElement>(find)].filter((el) => el.getClientRects().length > 0);
    if (!tiles.length) {
      if (++tries < WAIT_FRAMES) frame = requestAnimationFrame(go);
      return;
    }
    tiles.forEach((el, i) => {
      if (!still()) el.style.setProperty('--ed', `${steps[Math.min(i, steps.length - 1)]}ms`);
      el.setAttribute('data-in', '');
    });
    marked = tiles;
    timer = window.setTimeout(clear, steps[steps.length - 1] + rise + 20);
  };
  go();
}
