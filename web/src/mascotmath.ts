// The mascot's numbers, with no DOM and no React so node can test them (scripts/mascot.test.mjs).

type Range = [number, number];
type Rand = () => number;

/** A calm blink waits a random time in this range (ms); one blink in four is a double. */
export const BLINK_MS: Range = [3000, 6000];
/** At night the mascot rests: the same blink, slower. */
export const REST_BLINK_MS: Range = [9000, 13000];
/** A quiet micro-behaviour (weight shift, glance, peek) happens now and then, never in a rhythm. */
export const FIDGET_MS: Range = [15000, 30000];
/** With the pointer still (or none), a glance every so often. */
export const GLANCE_MS: Range = [2000, 4500];
/** The pointer must rest this long (ms) before the mascot looks around by itself. */
export const GLANCE_AFTER_MS = 3000;
/** How far the eyes may move, in the art's own units (the eyes are 5 units across). */
export const GAZE_CAP = { x: 4, y: 3 };
/** The pointer this far (px) from the mascot's centre, or more, pulls the eyes all the way to the cap. */
export const GAZE_REACH = 240;
/** The box turns at most this many degrees toward the pointer. */
export const TILT_MAX = 2.5;
/** Inside this radius (px) the lid cracks open in curiosity, up to CRACK_LIFT. */
export const CRACK_RADIUS = 110;
/** The lid's lift, in the art's units, for the quiet curious crack (about 10 degrees). */
export const CRACK_LIFT = 11;
/** Taps closer together than this (ms) count as a streak; this many in a streak make it flustered. */
export const STREAK_MS = 700;
export const FLUSTER_TAPS = 5;
/** How long a flustered rattle lasts, then how long taps only squish. */
export const FLUSTER_MS = 1100;
export const COOL_MS = 1500;
/** Characters typed that carry the eyes from the far left to the far right of their range. */
export const TYPED_SPAN = 48;

/** A random wait inside [lo, hi]; `rand` is Math.random, injected for the test. */
export const wait = ([lo, hi]: Range, rand: Rand = Math.random) => lo + rand() * (hi - lo);

const clamp = (n: number) => Math.max(-1, Math.min(1, n));

/** Where the eyes look for a pointer at (dx, dy) px from the mascot: each axis moves in proportion to the distance and stops at the cap. */
export function gaze(dx: number, dy: number, cap = GAZE_CAP, reach = GAZE_REACH): [number, number] {
  return [clamp(dx / reach) * cap.x, clamp(dy / reach) * cap.y];
}

/** The box's turn, in degrees, toward a pointer dx px to the side. */
export const tilt = (dx: number, reach = GAZE_REACH, max = TILT_MAX) => clamp(dx / reach) * max;

/** The lid's lift for a pointer `dist` px away: none outside the radius, easing up to `lift` at the centre. */
export function crack(dist: number, radius = CRACK_RADIUS, lift = CRACK_LIFT) {
  if (dist >= radius) return 0;
  const near = 1 - dist / radius;
  return near * near * (3 - 2 * near) * lift; // smoothstep: no jump at the edge
}

/** One blink in four is a double blink. */
export const isDouble = (rand: Rand = Math.random) => rand() < 0.25;

/** A random item that is not `prev` (when there is a choice), so a behaviour never plays twice in a row. */
export function pick<T>(items: readonly T[], prev: T | null, rand: Rand = Math.random): T {
  const pool = items.length > 1 ? items.filter((i) => i !== prev) : items;
  return pool[Math.min(pool.length - 1, Math.floor(rand() * pool.length))];
}

/** A glance target inside the gaze cap: one time in three straight back to the centre, else a clear look off to a side. */
export function glanceTarget(rand: Rand = Math.random, cap = GAZE_CAP): [number, number] {
  if (rand() < 1 / 3) return [0, 0];
  const side = rand() < 0.5 ? -1 : 1;
  return [side * (0.5 + 0.5 * rand()) * cap.x, (rand() * 2 - 1) * cap.y];
}

/** Where the eyes look while text of `len` characters is typed: left to right as it grows, a touch down at the text. */
export function typedGaze(len: number, cap = GAZE_CAP, span = TYPED_SPAN): [number, number] {
  const along = Math.min(Math.max(len, 0) / span, 1);
  return [(along * 2 - 1) * cap.x, cap.y * 0.5];
}

export type TapState = { streak: number; last: number; coolUntil: number };
export type TapKind = 'hop' | 'flustered' | 'none';
export const NO_TAPS: TapState = { streak: 0, last: -Infinity, coolUntil: -Infinity };

/** A tap lands at `now` (ms). A quick streak ends in a flustered rattle, then taps only squish for a while. */
export function tap(s: TapState, now: number): [TapState, TapKind] {
  if (now < s.coolUntil) return [s, 'none'];
  const streak = now - s.last <= STREAK_MS ? s.streak + 1 : 1;
  if (streak >= FLUSTER_TAPS) return [{ streak: 0, last: now, coolUntil: now + FLUSTER_MS + COOL_MS }, 'flustered'];
  return [{ streak, last: now, coolUntil: -Infinity }, 'hop'];
}
