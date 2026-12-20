// The mascot's numbers, with no DOM and no React so node can test them (scripts/mascot.test.mjs).

/** A calm blink waits a random time in this range (ms). */
export const BLINK_MS: [number, number] = [5000, 8000];
/** At night the mascot rests: the same blink, slower. */
export const REST_BLINK_MS: [number, number] = [9000, 13000];
/** An opt-in fidget happens now and then, never in a rhythm. */
export const FIDGET_MS: [number, number] = [20000, 40000];
/** How far the eyes may move, in the art's own units (the eyes are 5 units across). */
export const GAZE_CAP = { x: 4, y: 3 };
/** The pointer this far (px) from the mascot's centre, or more, pulls the eyes all the way to the cap. */
export const GAZE_REACH = 240;

/** A random wait inside [lo, hi]; `rand` is Math.random, injected for the test. */
export const wait = ([lo, hi]: [number, number], rand: () => number = Math.random) => lo + rand() * (hi - lo);

const clamp = (n: number) => Math.max(-1, Math.min(1, n));

/** Where the eyes look for a pointer at (dx, dy) px from the mascot: each axis moves in proportion to the distance and stops at the cap. */
export function gaze(dx: number, dy: number, cap = GAZE_CAP, reach = GAZE_REACH): [number, number] {
  return [clamp(dx / reach) * cap.x, clamp(dy / reach) * cap.y];
}
