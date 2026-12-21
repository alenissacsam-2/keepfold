// Home's plain functions (w../src/dash/home/weekTitle.ts) for what the page words: a weekly digest's title split into its week and its dates.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { splitWeekTitle } from '../src/dash/home/weekTitle.ts';
import { clip, pageTitle } from '../src/dash/home/chatTitle.ts';

test('a weekly digest title is the week number and two days, and says whether today is inside it', () => {
  const w = splitWeekTitle('Week 51 of 2026 (14 Dec to 20 Dec 2026)', '2026-12-21');
  assert.deepEqual(w, { n: 51, start: '2026-12-14', end: '2026-12-20', current: false });
  assert.equal(splitWeekTitle('Week 51 of 2026 (14 Dec to 20 Dec 2026)', '2026-12-17').current, true);
  assert.deepEqual(splitWeekTitle('Week 1 of 2027 (28 Dec to 3 Jan 2027)', '2026-12-30'), { n: 1, start: '2026-12-28', end: '2027-01-03', current: true });
  assert.equal(splitWeekTitle('CV draft v4', '2026-12-21'), null);
});

test('a chat titled only by its app and day takes the first words the learner said', () => {
  const body = 'Timeline: · Source: Gemini CLI · Date: 2026-12-21\n\nWho: me and Gemini CLI\n\n**Me:**\n```\n\nFix the [login](http://x.test) bug on https://x.test/a\nmore\n\n**Me:** later';
  assert.equal(pageTitle('Gemini CLI chat 2026-12-21', body), 'Fix the login bug on');
  assert.equal(pageTitle('Gemini CLI chat 2026-12-21', 'no turns here'), 'Gemini CLI chat 2026-12-21');
  assert.equal(pageTitle('Keepfold architecture', body), 'Keepfold architecture');
});

test('a long or part-cut title ends at a word with an ellipsis, never mid-word', () => {
  assert.equal(clip('short title'), 'short title');
  assert.equal(clip('alpha beta gamma delta', 15), 'alpha beta…');
  assert.equal(clip('Keepfold: tidy the importer and also co…'), 'Keepfold: tidy the importer and also…');
  assert.equal(clip('oneword'.repeat(20), 20), 'oneword'.repeat(20).slice(0, 19) + '…');
});
