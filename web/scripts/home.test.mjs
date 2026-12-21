// Home's plain functions (w../src/dash/home/weekTitle.ts) for what the page words: a weekly digest's title split into its week and its dates.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { splitWeekTitle } from '../src/dash/home/weekTitle.ts';

test('a weekly digest title is the week number and two days, and says whether today is inside it', () => {
  const w = splitWeekTitle('Week 51 of 2026 (14 Dec to 20 Dec 2026)', '2026-12-21');
  assert.deepEqual(w, { n: 51, start: '2026-12-14', end: '2026-12-20', current: false });
  assert.equal(splitWeekTitle('Week 51 of 2026 (14 Dec to 20 Dec 2026)', '2026-12-17').current, true);
  assert.deepEqual(splitWeekTitle('Week 1 of 2027 (28 Dec to 3 Jan 2027)', '2026-12-30'), { n: 1, start: '2026-12-28', end: '2027-01-03', current: true });
  assert.equal(splitWeekTitle('CV draft v4', '2026-12-21'), null);
});
