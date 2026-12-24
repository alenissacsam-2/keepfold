// Needs you on Home (needsQueue.ts): which question is asked first, what Later does, and what an empty queue is.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { SHOWN, inOrder, snooze, waitingCount } from '../src/dash/home/needsQueue.ts';

const need = (id) => ({ id, kind: 'k', text: id, yes: { path: '/y', body: {}, said: 'y' }, no: { path: '/n', body: {}, said: 'n' } });
const ids = (list) => list.map((n) => n.id);
const abc = [need('a'), need('b'), need('c')];

test('questions are asked in the order the app lists them', () => {
  assert.deepEqual(ids(inOrder(abc, [])), ['a', 'b', 'c']);
});

test('Later sends a question to the back, and the next one is asked', () => {
  assert.deepEqual(ids(inOrder(abc, snooze([], 'a'))), ['b', 'c', 'a']);
  assert.deepEqual(ids(inOrder(abc, snooze(snooze([], 'a'), 'b'))), ['c', 'a', 'b']);
});

test('a question put off twice goes behind the ones put off after it', () => {
  assert.deepEqual(snooze(['a', 'b'], 'a'), ['b', 'a']);
  assert.deepEqual(ids(inOrder(abc, snooze(['a', 'b'], 'a'))), ['c', 'b', 'a']);
});

test('answering removes the question: the app sends the new list and the rest keep their order', () => {
  const later = snooze([], 'a');
  assert.deepEqual(ids(inOrder([need('b'), need('c')], later)), ['b', 'c']); // a was answered while put off
  assert.deepEqual(ids(inOrder([need('a'), need('c')], later)), ['c', 'a']);
});

test('an empty queue stays empty, and a stale Later changes nothing', () => {
  assert.deepEqual(inOrder([], []), []);
  assert.deepEqual(inOrder([], ['gone']), []);
  assert.deepEqual(ids(inOrder(abc, ['gone'])), ['a', 'b', 'c']);
});

test('Home asks at most three', () => {
  assert.equal(SHOWN, 3);
});

test('the count drops with each answered question before the list is asked again', () => {
  const view = { count: 5, today: [{ type: 'pending', key: 'p1' }, { type: 'pending', key: 'p2' }] };
  const done = new Set(['pending:p1']);
  assert.equal(waitingCount(view, 1, done), 4);
  assert.equal(waitingCount(view, 2, new Set()), 5);
  assert.equal(waitingCount({ today: [] }, 0, new Set()), 0);
});
