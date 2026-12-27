// The toast slots (toastSlots.ts, used by feedback.tsx): a progress toast and a failed result stay on screen, an info toast takes a free slot or
// evicts only an info toast, and a finished ok progress toast can be evicted like any info toast.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { evictFor, isSticky } from '../src/toastSlots.ts';

test('a progress toast (no timeout) is sticky; an info or ok toast with a timeout is not', () => {
  assert.equal(isSticky(undefined, false, 0), true);
  assert.equal(isSticky(undefined, false, 3000), false);
  assert.equal(isSticky('ok', false, 3000), false);
  assert.equal(isSticky('error', false, 6000), true);
  assert.equal(isSticky(undefined, true, 4000), true);
});

test('a progress toast survives an info toast: the info waits in the free slot, or evicts only the info toast', () => {
  const progress = { id: 'p', sticky: isSticky(undefined, false, 0) };
  assert.deepEqual(evictFor([progress], false), []);
  assert.deepEqual(evictFor([progress, { id: 'i', sticky: false }], false), [{ id: 'i', sticky: false }]);
});

test('a failed progress result stays: an info toast evicts the other toast, not the failed one', () => {
  const failed = { id: 'p', sticky: isSticky('error', false, 6000) };
  assert.deepEqual(evictFor([failed, { id: 'i', sticky: false }], false), [{ id: 'i', sticky: false }]);
  // the same toast after end('error'): feedback.tsx flips its flag, so it is sticky from then on
  const ended = { id: 'p', sticky: false };
  ended.sticky = true;
  assert.deepEqual(evictFor([ended, { id: 'i', sticky: false }], false), [{ id: 'i', sticky: false }]);
});

test('an ok result can be evicted like any info toast, and two sticky toasts leave an info toast only said aloud', () => {
  const okResult = { id: 'p', sticky: false };
  assert.deepEqual(evictFor([okResult, { id: 'i', sticky: false }], false), [okResult, { id: 'i', sticky: false }]);
  assert.equal(evictFor([{ id: 'a', sticky: true }, { id: 'b', sticky: true }], false), null);
});
