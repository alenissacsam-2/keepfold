// The ProgressBtn check (web/src/kit/progressDone.ts): when it shows, and when a new run clears it.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { doneStep } from '../src/kit/progressDone.ts';

test('a run that ends ok shows the check', () => {
  assert.equal(doneStep(true, false, true), 'show');
});

test('a run that ends not ok, or no run at all, shows nothing', () => {
  assert.equal(doneStep(true, false, false), null);
  assert.equal(doneStep(false, false, true), null);
});

test('a new run clears the check at once, so Done never sticks over a busy button', () => {
  assert.equal(doneStep(false, true, true), 'reset');
  assert.equal(doneStep(true, true, false), 'reset');
});
