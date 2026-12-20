// The mascot's numbers (mascotmath.ts): blinks, glances, the gaze and tilt caps, the lid's crack, the tap streak, no-repeat picks.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  BLINK_MS, COOL_MS, CRACK_LIFT, CRACK_RADIUS, FIDGET_MS, FLUSTER_MS, FLUSTER_TAPS, GAZE_CAP, GLANCE_MS, NO_TAPS, REST_BLINK_MS,
  STREAK_MS, TILT_MAX, crack, gaze, glanceTarget, isDouble, pick, tap, tilt, typedGaze, wait,
} from '../src/mascotmath.ts';

/** A fixed dice: each call returns the next value, then repeats the last. */
const dice = (...vals) => { let i = 0; return () => vals[Math.min(i++, vals.length - 1)]; };

test('a calm blink waits between 3 and 6 seconds, whatever the dice say', () => {
  assert.deepEqual(BLINK_MS, [3000, 6000]);
  assert.equal(wait(BLINK_MS, () => 0), 3000);
  assert.equal(wait(BLINK_MS, () => 0.5), 4500);
  assert.ok(wait(BLINK_MS, () => 0.999999) < 6000);
  for (let i = 0; i < 1000; i++) {
    const w = wait(BLINK_MS);
    assert.ok(w >= 3000 && w < 6000);
  }
});

test('one blink in four is a double', () => {
  assert.equal(isDouble(() => 0), true);
  assert.equal(isDouble(() => 0.249), true);
  assert.equal(isDouble(() => 0.25), false);
  let doubles = 0;
  for (let i = 0; i < 10000; i++) doubles += isDouble() ? 1 : 0;
  assert.ok(doubles > 2200 && doubles < 2800, `${doubles} doubles in 10000`);
});

test('rest blinks more slowly than calm, and a micro-behaviour is rarer than a blink', () => {
  assert.ok(REST_BLINK_MS[0] > BLINK_MS[1]);
  assert.deepEqual(FIDGET_MS, [15000, 30000]);
  assert.ok(FIDGET_MS[0] > BLINK_MS[1]);
  assert.deepEqual(GLANCE_MS, [2000, 4500]);
});

test('the gaze follows the pointer and stops at the cap', () => {
  assert.deepEqual(gaze(0, 0), [0, 0]);
  const [x, y] = gaze(120, -120);
  assert.ok(x > 0 && y < 0 && x < GAZE_CAP.x && -y < GAZE_CAP.y);
  assert.deepEqual(gaze(5000, -5000), [GAZE_CAP.x, -GAZE_CAP.y]);
  assert.deepEqual(gaze(-1e9, 1e9), [-GAZE_CAP.x, GAZE_CAP.y]);
});

test('the box turns a few degrees toward the pointer and never more', () => {
  assert.equal(tilt(0), 0);
  assert.ok(tilt(100) > 0 && tilt(100) < TILT_MAX);
  assert.ok(tilt(-100) < 0);
  assert.equal(tilt(1e9), TILT_MAX);
  assert.equal(tilt(-1e9), -TILT_MAX);
  assert.ok(TILT_MAX >= 2 && TILT_MAX <= 3);
});

test('the lid cracks only inside the radius, easing up to the lift, with no jump at the edge', () => {
  assert.equal(crack(CRACK_RADIUS), 0);
  assert.equal(crack(CRACK_RADIUS * 3), 0);
  assert.equal(crack(0), CRACK_LIFT);
  let prev = -1;
  for (let d = CRACK_RADIUS; d >= 0; d -= 5) {
    const c = crack(d);
    assert.ok(c >= prev && c <= CRACK_LIFT);
    prev = c;
  }
  assert.ok(crack(CRACK_RADIUS - 1) < 0.01);
});

test('a micro-behaviour never plays twice in a row, and every one gets its turn', () => {
  const all = ['shift', 'glance', 'peek'];
  let prev = null;
  const seen = new Set();
  for (let i = 0; i < 3000; i++) {
    const next = pick(all, prev);
    assert.notEqual(next, prev);
    seen.add(next);
    prev = next;
  }
  assert.equal(seen.size, 3);
  assert.equal(pick(['only'], 'only'), 'only'); // no choice: it repeats rather than failing
  assert.equal(pick(all, 'shift', () => 0.999999), 'peek');
  assert.equal(pick(all, null, () => 0), 'shift');
});

test('a glance stays inside the gaze cap; one time in three it goes back to the centre', () => {
  assert.deepEqual(glanceTarget(dice(0.1)), [0, 0]);
  assert.deepEqual(glanceTarget(dice(0.9, 0.1, 1, 0.5)), [-GAZE_CAP.x, 0]); // left, as far as the cap, level
  for (let i = 0; i < 2000; i++) {
    const [x, y] = glanceTarget();
    assert.ok(Math.abs(x) <= GAZE_CAP.x && Math.abs(y) <= GAZE_CAP.y);
  }
  let centred = 0;
  for (let i = 0; i < 9000; i++) centred += glanceTarget().every((v) => v === 0) ? 1 : 0;
  assert.ok(centred > 2600 && centred < 3400, `${centred} centred in 9000`);
});

test('while text is typed the eyes go from left to right and stop at the cap', () => {
  assert.deepEqual(typedGaze(0), [-GAZE_CAP.x, GAZE_CAP.y / 2]);
  assert.equal(typedGaze(24)[0], 0);
  assert.equal(typedGaze(48)[0], GAZE_CAP.x);
  assert.equal(typedGaze(5000)[0], GAZE_CAP.x);
  assert.ok(typedGaze(10)[0] < typedGaze(30)[0]);
});

test('taps in a quick streak end in a flustered rattle, then taps only squish for a while', () => {
  assert.equal(FLUSTER_TAPS, 5);
  let s = NO_TAPS, kind, t = 1000;
  for (let i = 1; i < FLUSTER_TAPS; i++, t += STREAK_MS - 100) {
    [s, kind] = tap(s, t);
    assert.equal(kind, 'hop', `tap ${i}`);
  }
  [s, kind] = tap(s, t);
  assert.equal(kind, 'flustered');
  const flusteredAt = t;
  // taps during the rattle and the cool-down do nothing but squish (no new reaction, no streak counted)
  for (const dt of [50, FLUSTER_MS, FLUSTER_MS + COOL_MS - 1]) assert.equal(tap(s, flusteredAt + dt)[1], 'none');
  // after the cool-down it is an ordinary tap again, and the streak starts from one
  [s, kind] = tap(s, flusteredAt + FLUSTER_MS + COOL_MS);
  assert.equal(kind, 'hop');
  assert.equal(s.streak, 1);
});

test('taps further apart than the streak window never fluster it', () => {
  let s = NO_TAPS;
  for (let i = 0, t = 0; i < 40; i++, t += STREAK_MS + 1) {
    let kind;
    [s, kind] = tap(s, t);
    assert.equal(kind, 'hop');
    assert.equal(s.streak, 1);
  }
});

test('tap is pure: it returns a new state and leaves the old one alone', () => {
  const before = { ...NO_TAPS };
  const [next] = tap(NO_TAPS, 500);
  assert.deepEqual(NO_TAPS, before);
  assert.notEqual(next, NO_TAPS);
});
