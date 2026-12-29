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

// People: who matters now (peopleRank.ts), over plain page rows.
import { namedIn, namesOf, rankPeople } from '../src/dash/home/peopleRank.ts';

const person = (id, title) => ({ id, title, kind: 'person' });
const note = (id, day, body, links = []) => ({ id, title: id, kind: 'note', date: day, body, links });
const PEOPLE = [person('aditya', 'Aditya'), person('meera', 'Meera Nair'), person('rohan', 'Rohan'), person('dev', 'Dev')];

test('a person is named by their full title, or a first name of three letters no one else shares', () => {
  const n = namesOf([person('a', 'Asha Devi'), person('b', 'Asha Rao'), person('c', 'Meera Nair'), person('d', 'Jo Smith')]);
  assert.equal(n.get('meera nair'), 'c');
  assert.equal(n.get('meera'), 'c');
  assert.equal(n.has('asha'), false); // two Ashas: only the full titles point
  assert.equal(n.has('jo'), false); // too short to be a name on its own
});

test('people are ranked by this week then this month, so a page that was only touched ranks no one', () => {
  const pages = [...PEOPLE.map((p) => ({ ...p, updated: '2026-12-23' })), // every person page touched today by a night run
    note('n1', '2026-12-22', 'Went through BFS with Meera Nair.'), note('n2', '2026-12-20', 'Meera shared notes.'),
    note('n3', '2026-12-10', 'Rohan said the lab is due.'), note('n4', '2026-12-21', 'Lab questions', ['rohan']), note('n5', '2026-11-01', 'Meera, long ago')];
  const r = rankPeople(pages, '2026-12-23');
  assert.deepEqual(r.map((x) => x.page.id), ['meera', 'rohan', 'aditya', 'dev']);
  assert.deepEqual([r[0].week, r[0].month], [2, 2]); // the note of 1 Nov is not this month
  assert.deepEqual([r[1].week, r[1].month, r[1].linked], [1, 2, 1]);
  assert.deepEqual([r[2].week, r[2].month, r[2].linked], [0, 0, 0]); // Aditya: touched, never named
});

test('a name inside a longer word is not a mention, and a name in another script keeps its vowel signs', () => {
  const pages = [person('dev', 'Dev'), person('adi', 'आदित्य'), note('n1', '2026-12-22', 'A new Device arrived, and the Devil too.'), note('n2', '2026-12-22', 'आदित्य ने बुलाया')];
  const r = rankPeople(pages, '2026-12-23');
  assert.equal(r.find((x) => x.page.id === 'dev').week, 0);
  assert.equal(r.find((x) => x.page.id === 'adi').week, 1);
});

test('a hidden person is left out, generated pages and other people count for no one, and ties keep the page order', () => {
  const pages = [...PEOPLE, { id: 'wk', title: 'Week', kind: 'rollup', date: '2026-12-22', body: 'Meera Nair', links: [] }, { ...person('x', 'X'), body: 'Meera Nair', date: '2026-12-22' }];
  const r = rankPeople(pages, '2026-12-23', new Set(['rohan']));
  assert.deepEqual(r.map((x) => x.page.id), ['aditya', 'meera', 'dev', 'x']);
  assert.ok(r.every((x) => x.week === 0));
});

test('a page with no day, and a bad today, rank no one and break nothing', () => {
  const pages = [...PEOPLE, { id: 'u', title: 'u', kind: 'note', body: 'Meera Nair', links: ['meera'] }];
  assert.equal(rankPeople(pages, '2026-12-23').find((x) => x.page.id === 'meera').month, 0);
  assert.equal(rankPeople(pages, 'x').length, 4);
  assert.deepEqual(rankPeople([], '2026-12-23'), []);
});

// The live app's rows carry no body: `said` names a chat, `excerpt` is the opening that a mention is read from.
test('a live row names a chat by the server\'s `said` and still reads a snapshot\'s body', () => {
  assert.equal(pageTitle('Gemini CLI chat 2026-12-21', undefined, 'Fix the login bug on'), 'Fix the login bug on');
  assert.equal(pageTitle('Keepfold architecture', undefined, 'Fix the login bug'), 'Keepfold architecture'); // only a generic title is replaced
  assert.equal(pageTitle('Gemini CLI chat 2026-12-21', undefined, ''), 'Gemini CLI chat 2026-12-21');
});

test('a live home names the people on the server: `mentions` counts like a body read here', () => {
  const pages = [person('meera', 'Meera Nair'), { id: 'n1', title: 'n1', kind: 'note', date: '2026-12-22', links: [] }, { id: 'n2', title: 'n2', kind: 'note', date: '2026-11-01', links: [] }];
  const r = rankPeople(pages, '2026-12-23', new Set(), { n1: ['meera'], n2: ['meera'] }).find((x) => x.page.id === 'meera');
  assert.deepEqual([r.week, r.month], [1, 1]); // the page of 1 Nov is not this month, whoever it names
});

// The names a page mentions: the cases tests/test_home_slim.py runs through the server's port (home_pages.mentioned) too.
import { readFileSync } from 'node:fs';

test('the people a text names are those the server finds: the shared fixture', () => {
  const fx = JSON.parse(readFileSync(new URL('../../tests/fixtures/people_mentions.json', import.meta.url), 'utf8'));
  const names = namesOf(fx.people.map((p) => person(p.id, p.title)));
  for (const c of fx.cases) assert.deepEqual(namedIn(c.text, names), c.ids, c.text);
});
