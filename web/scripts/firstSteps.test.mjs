// Home's first steps (firstSteps.ts) and the export offer's job reading (importJob.ts): which steps are left, and when an import counts as done.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { doneOf, stepsLeft } from '../src/dash/home/firstSteps.ts';
import { importOutcome } from '../src/dash/home/importJob.ts';

const none = { imported: false, connected: false, hasPlan: false };

test('a fresh student sees plan, connect and import, in that order', () => {
  assert.deepEqual(stepsLeft(true, none), ['plan', 'connect', 'import']);
});

test('a fresh memory vault sees import, connect and ask', () => {
  assert.deepEqual(stepsLeft(false, none), ['import', 'connect', 'ask']);
});

test('each step leaves when its own work is done, and the others stay', () => {
  assert.deepEqual(stepsLeft(true, { ...none, hasPlan: true }), ['connect', 'import']);
  assert.deepEqual(stepsLeft(true, { ...none, connected: true }), ['plan', 'import']);
  assert.deepEqual(stepsLeft(true, { ...none, imported: true }), ['plan', 'connect']);
  assert.deepEqual(stepsLeft(false, { ...none, imported: true, connected: true }), ['ask']);
});

test('a student with every step done has none left; "ask" is never done', () => {
  assert.deepEqual(stepsLeft(true, { imported: true, connected: true, hasPlan: true }), []);
  assert.ok(stepsLeft(false, { imported: true, connected: true, hasPlan: true }).includes('ask'));
});

test('the home data says what is done: imported from get_started first, a plan from the paths, connected only when true', () => {
  assert.deepEqual(doneOf({}), none);
  assert.equal(doneOf({ get_started: { imported: true } }).imported, true);
  assert.equal(doneOf({ imported: true }).imported, true);
  assert.equal(doneOf({ imported: true, get_started: { imported: false } }).imported, false);
  assert.equal(doneOf({ paths: [{}] }).hasPlan, true);
  assert.equal(doneOf({ paths: [] }).hasPlan, false);
  assert.equal(doneOf({ connected: 'yes' }).connected, false);
  assert.equal(doneOf({ connected: true }).connected, true);
});

test('an import job is done unless it failed, was cancelled, or stopped for something it needs', () => {
  assert.equal(importOutcome(null), 'done');
  assert.equal(importOutcome({ running: false, result: { ok: true } }), 'done');
  assert.equal(importOutcome({ running: false, error: 'boom' }), 'failed');
  assert.equal(importOutcome({ running: false, result: { ok: false } }), 'failed');
  assert.equal(importOutcome({ running: false, result: { cancelled: true } }), 'failed');
  assert.equal(importOutcome({ running: false, result: { need: 'embed' } }), 'failed');
  assert.equal(importOutcome({ running: false, result: { error: 'no_answer' } }), 'failed');
});
