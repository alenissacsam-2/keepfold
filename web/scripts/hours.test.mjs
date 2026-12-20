// screens/hours.ts: the wrap-up's day log, from a fixture of what two AI apps kept (the server lists each app's rows newest first).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { byHour } from '../src/screens/hours.ts';

const LEARNED = [
  { session: 's2', client: 'Claude', rows: [{ text: 'late note', id: 'a3', time: '16:40' }, { text: 'second at nine', id: 'a2', time: '09:05' }, { text: 'first at nine', id: 'a1', time: '09:05' }] },
  { session: 's1', client: 'Gemini', rows: [{ text: 'noon fact', id: 'b2', time: '12:10' }, { text: 'early fact', id: 'b1', time: '09:55' }] },
];

test('every kept item lands in the hour it was kept, in time order', () => {
  const day = byHour(LEARNED);
  assert.deepEqual(day.map((h) => h.hour), ['09:00', '12:00', '16:00']);
  assert.deepEqual(day[0].rows.map((r) => r.id), ['a1', 'a2', 'b1']);
  assert.deepEqual(day[0].rows.map((r) => r.client), ['Claude', 'Claude', 'Gemini']);
  assert.equal(day[2].rows[0].text, 'late note');
});

test('nothing kept is an empty log, and the input is left as it was', () => {
  assert.deepEqual(byHour([]), []);
  assert.equal(LEARNED[0].rows[0].id, 'a3');
});
