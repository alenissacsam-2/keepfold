// The Study page's model (web/src/dash/study/model.ts): the bar, topic and subject numbers, from one fixture.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { companiesOf, countsLine, coursesOf, hasMinutes, pathConcepts, pathsOf, sheetBars, topicsOfPath, whereYouAre } from '../src/dash/study/paths.ts';
import { appTitle, topicsOf, weekBars } from '../src/dash/study/model.ts';

const exam = { id: 'a/os', kind: 'exam', company: 'Operating systems', days_left: 3, domains: ['Systems'], readiness: { solid: 3, total: 6, share: 0.77, before: 0.64, forecast: null, calibrating: null } };
const node = (id, domain, r, due) => ({ id, kind: 'concept', title: id, domain, r, next_due: due ?? null });
const home = {
  pages: [],
  day: '2026-12-16',
  today: [{ kind: 'unchecked', id: 'c/1', title: 'Paging' }, { kind: 'refresh', id: 'c/2', title: 'TLB' }],
  counts: { solid: 3, learning: 1, needs_refresh: 0, unverified: 0, not_started: 4 },
  graph: {
    nodes: [
      { id: 'd/sys', kind: 'domain', title: 'Systems' }, { id: 'd/net', kind: 'domain', title: 'Networks' },
      node('c/a', 'd/sys', 0.9, '2026-12-20'), node('c/b', 'd/sys', 0.5, '2026-12-16'), node('c/c', 'd/sys', undefined),
      node('c/d', 'd/net', 0.8), node('c/e', 'd/net', 0.6),
    ],
  },
};

test('the bars: heights are a share of the busiest day and today is lit', () => {
  const days = ['2026-12-14', '2026-12-15', '2026-12-16', '2026-12-17', '2026-12-18', '2026-12-19', '2026-12-20'].map((day, i) => ({ day, answers: [4, 8, 6, 0, 0, 0, 0][i] }));
  assert.deepEqual(weekBars(days, '2026-12-16'), { values: [50, 100, 75, 0, 0, 0, 0], lit: 2, total: 18 });
  assert.equal(weekBars(days, '2027-01-01').lit, undefined);
  assert.equal(weekBars(undefined, '2026-12-16'), null);
  assert.deepEqual(weekBars([{ day: 'd', answers: 0 }], 'd').values, [0]);
});

test('topics: the test covers its domains, each with the mean recall of its concepts (never reviewed counts 0); the weakest is hot (when there are two or more)', () => {
  const t = topicsOf(home, exam);
  assert.deepEqual(t.map((x) => [x.title, x.pct, x.due, x.hot]), [['Systems', 47, '2026-12-16', false]]);
  const all = topicsOf(home, undefined);
  assert.deepEqual(all.map((x) => [x.title, x.pct, x.hot]), [['Networks', 70, false], ['Systems', 47, true]]);
});

test('topics: more than six keeps the six weakest', () => {
  const nodes = [];
  for (let i = 0; i < 8; i++) nodes.push({ id: `d${i}`, kind: 'domain', title: `D${i}` }, node(`c${i}`, `d${i}`, i / 10));
  const t = topicsOf({ pages: [], graph: { nodes } }, undefined);
  assert.deepEqual(t.map((x) => x.pct), [50, 40, 30, 20, 10, 0]);
  assert.equal(t.at(-1).hot, true);
});

test('an application shows its title, and a bare id is read as words, never as a slug', () => {
  assert.equal(appTitle('Acme Corp', 'acme'), 'Acme Corp');
  assert.equal(appTitle('accenture-2026', 'accenture-2026'), 'Accenture 2026');
  assert.equal(appTitle('', 'idfc-first-associate-data-analyst'), 'Idfc First Associate Data Analyst');
  assert.equal(appTitle('infosys', 'infosys'), 'infosys');
});

// ---- learning paths (study/paths.ts), from a synthetic dashboard.paths fixture ----

const pathsHome = JSON.parse(readFileSync(new URL('./fixtures/paths.json', import.meta.url), 'utf8'));
const byId = (id) => pathsOf(pathsHome).find((p) => p.id === id);

test('paths: active first, then the latest study day, then title; the finished path goes last', () => {
  assert.deepEqual(pathsOf(pathsHome).map((p) => p.id), ['placement', 'civics', 'empty', 'coursework']);
});

test('paths: a dashboard without `paths`, or with an empty or junk one, gives nothing and throws nowhere', () => {
  for (const h of [{ pages: [] }, { pages: [], paths: [] }, { pages: [], paths: null }, { pages: [], paths: [null, {}] }]) assert.deepEqual(pathsOf(h), []);
});

test('path concepts join graph.nodes, skip unknown ids, and a concept can sit in two paths', () => {
  assert.deepEqual(pathConcepts(pathsHome, byId('placement')).map((c) => c.id), ['c/two-pointers', 'c/heaps']);
  assert.ok(pathConcepts(pathsHome, byId('civics')).some((c) => c.id === 'c/heaps'));
  assert.deepEqual(pathConcepts(pathsHome, byId('empty')), []);
  assert.deepEqual(pathConcepts({ pages: [] }, byId('placement')), []);
});

test('counts line: non-empty states in fixed order, the total and the Solid share; empty counts are zero', () => {
  assert.deepEqual(countsLine(byId('placement')), { parts: [{ state: 'solid', n: 1 }, { state: 'learning', n: 1 }], total: 2, solidPct: 50 });
  assert.deepEqual(countsLine(byId('empty')), { parts: [], total: 0, solidPct: 0 });
  assert.equal(countsLine({ id: 'x' }).total, 0);
});

test('where you are: the current phase, its place, heading and step; a path with no steps has none', () => {
  const w = whereYouAre(byId('placement'));
  assert.deepEqual([w.phase.id, w.n, w.of, w.section, w.step, w.last, w.finished], ['sprint-two', 2, 2, 'Day 5', 'Heaps drill', '2026-12-20', false]);
  const none = whereYouAre(byId('empty'));
  assert.deepEqual([none.n, none.of, none.step, none.finished], [1, 1, null, false]);
});

test('where you are: a finished path (every phase done, nothing current) and a bare row', () => {
  const done = { id: 'd', status: 'done', phases: [{ id: 'p1', status: 'done' }], current: { phase: null }, last_day: '2026-11-01' };
  assert.deepEqual([whereYouAre(done).phase, whereYouAre(done).finished, whereYouAre(done).of, whereYouAre(done).last], [null, true, 1, '2026-11-01']);
  assert.equal(whereYouAre({ id: 'x' }).finished, true);
  assert.equal(whereYouAre(byId('coursework')).n, 0);
});

test('companies: grouped upcoming (nearest first), waiting, done, not applied; none for a path without companies', () => {
  const names = (cs) => cs.map((x) => x.company);
  const g = companiesOf(byId('placement'));
  assert.deepEqual([names(g.upcoming), names(g.waiting), names(g.done), names(g.idle)], [['Dyna', 'Acme'], [''], ['Zeta'], ['Pi']]);
  const none = { upcoming: [], waiting: [], done: [], idle: [] };
  assert.deepEqual(companiesOf(byId('civics')), none);
  assert.deepEqual(companiesOf({ id: 'x' }), none);
});

test('topics of a path count only the path concepts; none when the path has no concepts', () => {
  const t = topicsOfPath(pathsHome, byId('civics'));
  assert.deepEqual(t.map((x) => [x.title, x.pct]).sort(), [['Algorithms', 50], ['Civics', 30]]);
  assert.deepEqual(topicsOfPath(pathsHome, byId('placement')).map((x) => [x.title, x.pct]), [['Algorithms', 70]]);
  assert.deepEqual(topicsOfPath(pathsHome, byId('empty')), []);
});

test('a problem sheet: shares of the whole and of each topic; a phase with no sheet, or an empty one, gives none', () => {
  const phase = byId('placement').phases[1];
  assert.deepEqual(sheetBars(phase), { done: 3, total: 8, pct: 38, topics: [{ topic: 'Arrays', done: 3, total: 5, pct: 60 }, { topic: 'Graphs', done: 0, total: 3, pct: 0 }] });
  assert.equal(sheetBars(byId('placement').phases[0]), null);
  assert.equal(sheetBars({ ...phase, sheet: { done: 0, total: 0, topics: [] } }), null);
});

test('the week bars can draw active minutes; answers stay the default, and the totals follow the metric', () => {
  const week = byId('placement').week;
  assert.deepEqual(weekBars(week, '2026-12-21', 'minutes'), { values: [0, 100, 50], lit: 2, total: 18 });
  assert.deepEqual(weekBars(week, '2026-12-21'), { values: [0, 100, 40], lit: 2, total: 7 });
  assert.deepEqual(weekBars([{ day: 'd', answers: 3 }], 'd', 'minutes').values, [0]);
});

test('minutes are drawn only when the week has some', () => {
  assert.equal(hasMinutes(byId('placement').week), true);
  assert.equal(hasMinutes([{ day: 'd', answers: 3 }]), false);
  assert.equal(hasMinutes([{ day: 'd', answers: 3, minutes: 0 }]), false);
  assert.equal(hasMinutes(undefined), false);
});

test('courses: the SGPA to two places, the grade as written, the attendance share with what can be missed or must be attended, each mark as score/max', () => {
  const { sgpa, courses } = coursesOf(byId('coursework'));
  assert.equal(sgpa, '8.36');
  assert.deepEqual(courses.map((c) => [c.id, c.credits, c.grade]), [['os', 4, 'A+'], ['maths', 3, '7.5'], ['seminar', null, null], ['lab', 2, null]]);
  assert.deepEqual(courses[0].attendance, { pct: 85, miss: 5, need: 0 });
  assert.deepEqual(courses[0].marks, [{ id: 'os-mid', title: 'OS mid-term', text: '18/20' }, { id: 'os-quiz', title: 'OS quiz', text: '7.5' }]);
  assert.deepEqual(courses[1].attendance, { pct: 73, miss: 0, need: 4 });
  assert.deepEqual(courses[2].attendance, { pct: null, miss: 0, need: 0 });
});

test('courses: a mark with no score and a course with no attendance are skipped or null; other paths and junk give no courses and no SGPA', () => {
  const { courses } = coursesOf(byId('coursework'));
  assert.equal(courses[3].attendance, null);
  assert.deepEqual(courses[3].marks, []);
  for (const p of [byId('placement'), { ...byId('coursework'), courses: null, sgpa: null }, { ...byId('coursework'), courses: [null, {}], sgpa: 'x' }]) assert.deepEqual(coursesOf(p), { sgpa: null, courses: [] });
});

test('the counts line keeps Practiced apart: the ring share counts checked Solid only, the total holds both', () => {
  const c = countsLine({ counts: { solid: 1, practiced: 3, learning: 6 } });
  assert.equal(c.total, 10);
  assert.equal(c.solidPct, 10);
  assert.deepEqual(c.parts.map((x) => [x.state, x.n]), [['solid', 1], ['practiced', 3], ['learning', 6]]);
});

test('the reality check: forecast and offloading numbers, and nothing when there is nothing to compare', async () => {
  const { honestyOf } = await import('../src/dash/study/model.ts');
  const honesty = { forecast: { n: 2, passed: 1, mean: 0.6 }, offload: { total: 20, given: 4, own: 10, own_right: 7 } };
  assert.deepEqual(honestyOf({ pages: [], history: { honesty } }), { forecast: { pct: 60, passed: 1, n: 2 }, offload: { given: 4, total: 20, pct: 70 } });
  assert.deepEqual(honestyOf({ pages: [], history: { honesty: { forecast: null, offload: { total: 5, given: 0, own: 5, own_right: 5 } } } }), {});
  assert.deepEqual(honestyOf({ pages: [] }), {});
});
