// The mascot's numbers (mascotmath.ts): the calm blink waits 5-8 s, rest is slower, the gaze never passes its cap.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { BLINK_MS, FIDGET_MS, GAZE_CAP, REST_BLINK_MS, gaze, wait } from '../src/mascotmath.ts';

test('a calm blink waits between 5 and 8 seconds, whatever the dice say', () => {
  assert.deepEqual(BLINK_MS, [5000, 8000]);
  assert.equal(wait(BLINK_MS, () => 0), 5000);
  assert.equal(wait(BLINK_MS, () => 0.5), 6500);
  assert.ok(wait(BLINK_MS, () => 0.999999) < 8000);
  for (let i = 0; i < 1000; i++) {
    const w = wait(BLINK_MS);
    assert.ok(w >= 5000 && w < 8000);
  }
});

test('rest blinks more slowly than calm, and a fidget is rarer than a blink', () => {
  assert.ok(REST_BLINK_MS[0] > BLINK_MS[1]);
  assert.ok(FIDGET_MS[0] > BLINK_MS[1]);
});

test('the gaze follows the pointer and stops at the cap', () => {
  assert.deepEqual(gaze(0, 0), [0, 0]);
  const [x, y] = gaze(120, -120);
  assert.ok(x > 0 && y < 0 && x < GAZE_CAP.x && -y < GAZE_CAP.y);
  assert.deepEqual(gaze(5000, -5000), [GAZE_CAP.x, -GAZE_CAP.y]);
  assert.deepEqual(gaze(-1e9, 1e9), [-GAZE_CAP.x, GAZE_CAP.y]);
});
