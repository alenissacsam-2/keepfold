// The Study page's model (web/src/dash/study/model.ts): which scenario puts what first, and the ring and bar numbers, from one fixture.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { companiesOf, countsLine, pathConcepts, pathsOf, topicsOfPath, whereYouAre } from '../src/dash/study/paths.ts';
import { LAYOUT, SEGMENTS, appTitle, availability, firstClause, firstScenario, gaugeOf, subjectsOf, testOf, topicsOf, weekBars } from '../src/dash/study/model.ts';

const exam = { id: 'a/os', kind: 'exam', company: 'Operating systems', days_left: 3, domains: ['Systems'], readiness: { solid: 3, total: 6, share: 0.77, before: 0.64, forecast: null, calibrating: null } };
const mock = { id: 'a/job', kind: 'interview', company: 'Acme', days_left: 9, domains: [], readiness: { solid: 0, total: 0, share: null, before: null } };
const deadline = { id: 'plan/x', kind: 'deadline', company: 'Plan', days_left: 1, readiness: { solid: 0, total: 0, share: null } };
const node = (id, domain, r, due) => ({ id, kind: 'concept', title: id, domain, r, next_due: due ?? null });
const home = {
  pages: [],
  day: '2026-12-16',
  assessments: [deadline, exam, mock],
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

test('a plan deadline is not a test; the exam and the interview are found by kind', () => {
  assert.equal(testOf(home, 'exam').id, 'a/os');
  assert.equal(testOf(home, 'interview').id, 'a/job');
  assert.equal(testOf(home, 'explain'), undefined);
});

test('scenario availability and the one the page opens on', () => {
  const av = availability(home);
  assert.deepEqual([av.exam.on, av.interview.on, av.explain.on], [true, true, true]);
  assert.equal(firstScenario(av), 'exam');
  const none = availability({ pages: [], assessments: [deadline] });
  assert.deepEqual([none.exam.why, none.interview.why, none.explain.why], ['no-exam', 'no-interview', 'no-explain']);
  assert.equal(firstScenario(none), null);
  assert.equal(firstScenario(availability({ ...home, assessments: [mock] })), 'interview');
  assert.equal(availability({ pages: [], applications: [{ id: 'p/1' }] }).interview.on, true);
});

test('each scenario puts a different tile first, and every tile appears once', () => {
  assert.deepEqual(Object.values(LAYOUT).map((l) => l[0]), ['gauge', 'gauge', 'explain']);
  assert.equal(LAYOUT.interview[1], 'apps');
  for (const l of Object.values(LAYOUT)) assert.equal(new Set(l).size, l.length);
});

test('the ring: a test with weights reads its share, up from a week ago; segments follow the percent', () => {
  const g = gaugeOf(home, exam);
  assert.deepEqual(g, { pct: 77, before: 64, delta: 13, lit: Math.round((SEGMENTS * 77) / 100), basis: 'test', solid: 3, total: 6 });
  assert.equal(g.lit, 23);
});

test('the ring: no weights uses the Solid count; no tested topics falls back to the whole brain; empty is null', () => {
  assert.equal(gaugeOf(home, { readiness: { solid: 1, total: 4, share: null } }).pct, 25);
  const o = gaugeOf(home, mock);
  assert.deepEqual([o.pct, o.basis, o.before, o.delta, o.solid], [38, 'overview', null, null, 3]);
  assert.equal(gaugeOf({ pages: [], counts: {} }, undefined), null);
  assert.equal(gaugeOf(home, { readiness: { share: 0.5, total: 2, solid: 1, before: null } }).delta, null);
});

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

test('subjects: a plan with modules shows module n of m and its finished share; a plan with none has no step and no ring', () => {
  const rows = subjectsOf({ pages: [], subjects: [
    { id: 'history', title: 'History', step: { n: 1, of: 6 }, summary: null, last_day: null, started: '2026-12-21', due: 0 },
    { id: 'econ', title: 'Economics', step: { n: 3, of: 5 }, summary: 'Micro first', last_day: '2026-12-20', started: '2026-12-01', due: 4 },
    { id: 'cp', title: 'Placement prep', step: null, summary: 'Daily drills, then mocks.', last_day: null, started: '2026-12-01' },
  ] });
  assert.deepEqual(rows.map((r) => [r.step && `${r.step.n}/${r.step.of}`, r.pct, r.due]), [['1/6', 0, 0], ['3/5', 40, 4], [null, null, 0]]);
  assert.deepEqual(subjectsOf({ pages: [] }), []);
});

test('the first clause of a summary stops at a comma, a stop or a dash and is cut at 64 characters', () => {
  assert.equal(firstClause('Daily drills, then mocks.'), 'Daily drills');
  assert.equal(firstClause('Micro first - macro later'), 'Micro first');
  assert.equal(firstClause(null), null);
  assert.equal(firstClause('x'.repeat(80)).length, 64);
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

test('companies: open ones first, closed ones apart; none for a path without companies', () => {
  const c = companiesOf(byId('placement'));
  assert.deepEqual([c.open.map((x) => x.company), c.past.map((x) => x.company)], [['Acme'], ['Zeta']]);
  assert.deepEqual(companiesOf(byId('civics')), { open: [], past: [] });
  assert.deepEqual(companiesOf({ id: 'x' }), { open: [], past: [] });
});

test('topics of a path count only the path concepts; none when the path has no concepts', () => {
  const t = topicsOfPath(pathsHome, byId('civics'));
  assert.deepEqual(t.map((x) => [x.title, x.pct]).sort(), [['Algorithms', 50], ['Civics', 30]]);
  assert.deepEqual(topicsOfPath(pathsHome, byId('placement')).map((x) => [x.title, x.pct]), [['Algorithms', 70]]);
  assert.deepEqual(topicsOfPath(pathsHome, byId('empty')), []);
});
