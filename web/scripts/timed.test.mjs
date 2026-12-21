// The timed paper's clock and score rows (web/src/dash/study/timed.ts): the state of a sitting from the wall clock.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { begin, body, clock, left, next, points, sat, stop, sync } from '../src/dash/study/timed.ts';

const SECS = [{ id: 'quant', minutes: 20 }, { id: 'logical', minutes: 15 }, { id: 'coding', minutes: 30 }];
const T0 = 1_000_000;
const at = (s) => T0 + s * 1000;

test('the clock: m:ss, h:mm:ss past an hour, never negative', () => {
  assert.deepEqual([0, 9, 65, 1200, 3599, 3600, 5025, -4].map(clock), ['0:00', '0:09', '1:05', '20:00', '59:59', '1:00:00', '1:23:45', '0:00']);
});

test('time left comes from the wall clock, and the same object comes back until a section runs out', () => {
  const s = begin(SECS, T0);
  assert.equal(left(s, T0), 1200);
  assert.equal(left(s, at(0.5)), 1200); // a part second still counts as the second it is in
  assert.equal(left(s, at(61)), 1139);
  assert.equal(sync(s, at(1199)), s);
  assert.equal(left(s, at(5000)), 0);
});

test('a section that ran out is closed at its own end, so the next one keeps the time it already had', () => {
  const s = sync(begin(SECS, T0), at(1200 + 100)); // 100 s into logical
  assert.equal(s.at, 1);
  assert.deepEqual(s.spent, [1200]);
  assert.equal(left(s, at(1300)), 900 - 100);
});

test('a sleeping tab closes several sections at once, and the last one ends the paper', () => {
  const s = sync(begin(SECS, T0), at(60 * 100)); // 100 minutes in: all 65 minutes are gone
  assert.equal(s.over, true);
  assert.deepEqual(s.spent, [1200, 900, 1800]);
  assert.equal(left(s, at(60 * 100)), 0);
  assert.equal(sync(s, at(1e6)), s);
});

test('next: done early, the next section starts now; on the last section it ends the paper', () => {
  let s = next(begin(SECS, T0), at(300));
  assert.deepEqual([s.at, s.spent, left(s, at(300))], [1, [300], 900]);
  s = next(s, at(400));
  s = next(s, at(500));
  assert.equal(s.over, true);
  assert.deepEqual(s.spent, [300, 100, 100]);
  assert.equal(next(s, at(900)), s);
});

test('stop: the section being sat is closed where it is and the rest are not sat', () => {
  const s = stop(next(begin(SECS, T0), at(600)), at(660));
  assert.equal(s.over, true);
  assert.deepEqual(s.spent, [600, 60]);
  assert.deepEqual(sat(s), [{ id: 'quant', seconds: 600 }, { id: 'logical', seconds: 60 }]);
  assert.deepEqual(sat(stop(begin(SECS, T0), T0)), []); // stopped at once: nothing was sat
});

test('seconds spent never pass the section budget, whatever the clock says', () => {
  assert.deepEqual(next(begin(SECS, T0), at(99999)).spent, [1200]);
  assert.deepEqual(begin([], T0).over, true);
});

const rows = [{ id: 'quant', seconds: 1100 }, { id: 'logical', seconds: 800 }];
test('the body: typed marks become whole numbers with the seconds, a blank section is left out', () => {
  assert.deepEqual(body(rows, { quant: { correct: '12', total: ' 15 ' } }), { sections: { quant: { correct: 12, total: 15, seconds: 1100 } } });
  assert.deepEqual(body(rows, { quant: { correct: '0', total: '15' }, logical: { correct: '', total: '' } }).sections.quant.correct, 0);
});

test('the body: nothing typed, or marks that cannot be right, are named before anything is sent', () => {
  assert.deepEqual(body(rows, {}), { none: true });
  assert.deepEqual(body(rows, { quant: { correct: '', total: '' } }), { none: true });
  for (const m of [{ correct: '16', total: '15' }, { correct: '3', total: '0' }, { correct: '3', total: '' }, { correct: '', total: '5' }, { correct: '1.5', total: '5' }, { correct: '-1', total: '5' }, { correct: 'x', total: '5' }]) {
    assert.deepEqual(body(rows, { logical: m }), { bad: 'logical' }, JSON.stringify(m));
  }
});

test('the trend: the share right and the seconds a question, oldest first, as the server sent them', () => {
  const pts = points([{ day: '2026-12-01', correct: 12, total: 15, seconds: 900 }, { day: '2026-12-08', correct: 9, total: 10, seconds: 500 }]);
  assert.deepEqual(pts.map((p) => [p.day, p.pct, p.pace, p.text]), [['2026-12-01', 80, 60, '12/15'], ['2026-12-08', 90, 50, '9/10']]);
  assert.deepEqual(points(undefined), []);
});
