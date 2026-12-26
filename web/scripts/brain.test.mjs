// The Brain page's pure parts: the safe area and the fit, the zoom level and the label budget, "kept in the last hour",
// the filter, the List's order and the particle layout. Imported straight from the source (no DOM, no i18n).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fitBounds, labelBudget, safeArea, stageSafe, zoomAbout, zoomLevel } from '../src/dash/brain/camera.ts';
import { clusterAt, layoutOf, nearest, SLOTS, BUCKETS } from '../src/dash/brain/layout.ts';
import { countOf, firstRail, hasRails, slugWords, visibleRails } from '../src/dash/brain/railRows.ts';
import { agoOf, filterMask, fold, HOUR, inPreset, isDue, keptAt, keptLastHour, sortRows, wordsOf } from '../src/dash/brain/rules.ts';

test('the safe area: the bar and 16, the drawer and 16 only when open, the ask bar and 16, 16 on the left', () => {
  assert.deepEqual(safeArea({ bar: 110, dock: 88, drawer: 376, open: true }), { top: 126, right: 392, bottom: 104, left: 16 });
  assert.deepEqual(safeArea({ bar: 110, dock: 88, drawer: 376, open: false }), { top: 126, right: 16, bottom: 104, left: 16 });
  assert.equal(safeArea({ bar: 0, dock: 96, drawer: 0, open: false, sheet: 300 }).bottom, 412); // a phone's sheet sits above the tab bar
});

test('fitBounds puts the whole box inside the safe area, centred, and a lone point does not fill the screen', () => {
  const s = safeArea({ bar: 110, dock: 88, drawer: 376, open: true });
  const c = fitBounds([-2, -1, 2, 1], 1162, 900, s);
  const at = (x, y) => [x * c.k + c.x, y * c.k + c.y];
  const [l, t] = at(-2, -1), [r, b] = at(2, 1);
  assert.ok(l >= s.left - 1e-6 && r <= 1162 - s.right + 1e-6 && t >= s.top - 1e-6 && b <= 900 - s.bottom + 1e-6);
  assert.ok(Math.abs((l + r) / 2 - (s.left + (1162 - s.right)) / 2) < 1e-6 && Math.abs((t + b) / 2 - (s.top + (900 - s.bottom)) / 2) < 1e-6);
  assert.ok(fitBounds([0, 0, 0, 0], 800, 600, s, 40).k <= 40);
  // the drawer opening shrinks the free width: the same box fits smaller
  assert.ok(c.k < fitBounds([-2, -1, 2, 1], 1162, 900, safeArea({ bar: 110, dock: 88, drawer: 376, open: false })).k);
});

test('zoomAbout holds the point under the pointer still and stays within half to eight times the fit', () => {
  const c = { k: 100, x: 50, y: 20 }, z = zoomAbout(c, 100, 300, 200, 200);
  assert.ok(Math.abs((300 - z.x) / z.k - (300 - c.x) / c.k) < 1e-9);
  assert.equal(zoomAbout(c, 100, 0, 0, 1e9).k, 800);
  assert.equal(zoomAbout(c, 100, 0, 0, 1).k, 50);
});

test('the zoom level: halos under .55, the field to 1.25, the ego lens above', () => {
  assert.deepEqual([0.5, 0.549, 0.55, 1, 1.25, 1.251, 8].map(zoomLevel), ['halo', 'halo', 'field', 'field', 'field', 'ego', 'ego']);
});

test('the label budget keeps the strongest, never overlaps and never passes the cap', () => {
  const a = { id: 'a', x: 0, y: 0, w: 50, h: 20, pri: 1 }, b = { id: 'b', x: 40, y: 5, w: 50, h: 20, pri: 9 }, c = { id: 'c', x: 200, y: 0, w: 50, h: 20, pri: 5 };
  assert.deepEqual(labelBudget([a, b, c]).map((x) => x.id), ['b', 'c']);
  const many = Array.from({ length: 200 }, (_, i) => ({ id: String(i), x: i * 60, y: 0, w: 50, h: 20, pri: i }));
  assert.equal(labelBudget(many).length, 50);
  assert.equal(labelBudget(many, 7).length, 7);
});

test('kept in the last hour: from the data\'s own time, the hour is exclusive, an empty stamp is never fresh', () => {
  const now = Date.parse('2026-12-20T12:00:00Z');
  assert.equal(keptLastHour(keptAt('2026-12-20T11:00:01Z'), now), true);
  assert.equal(keptLastHour(keptAt('2026-12-20T11:00:00Z'), now), false);
  assert.equal(keptLastHour(keptAt('2026-12-20T12:00:30Z'), now), true); // a clock a little ahead
  assert.equal(keptLastHour(keptAt('2026-12-20T12:05:00Z'), now), false);
  assert.equal(keptLastHour(keptAt(undefined), now), false);
  assert.equal(keptLastHour(keptAt('2026-12-20'), now - 5 * HOUR), false); // a day with no time reads as midnight: not an hour
  assert.ok(isNaN(keptAt('not a time')));
});

test('due: today or earlier counts, tomorrow and no day do not', () => {
  assert.deepEqual(['2026-12-19', '2026-12-20', '2026-12-21', null, ''].map((d) => isDue(d, '2026-12-20')), [true, true, false, false, false]);
});

test('ago words: now under two minutes, minutes, hours, then days from the page\'s date', () => {
  const now = Date.parse('2026-12-20T12:00:00Z'), today = '2026-12-20';
  assert.deepEqual(agoOf(now - 60_000, '', now, today), { unit: 'now', n: 0 });
  assert.deepEqual(agoOf(now - 17 * 60_000, '', now, today), { unit: 'min', n: 17 });
  assert.deepEqual(agoOf(now - 3 * HOUR, '', now, today), { unit: 'hour', n: 3 });
  assert.deepEqual(agoOf(NaN, '2026-12-20', now, today), { unit: 'today', n: 0 });
  assert.deepEqual(agoOf(NaN, '2026-12-19', now, today), { unit: 'yesterday', n: 1 });
  assert.deepEqual(agoOf(NaN, '2026-12-16', now, today), { unit: 'day', n: 4 });
  assert.deepEqual(agoOf(NaN, '2026-12-13', now, today), { unit: 'week', n: 1 });
  assert.deepEqual(agoOf(NaN, '2026-09-20', now, today), { unit: 'month', n: 3 });
  assert.deepEqual(agoOf(NaN, '', now, today), { unit: 'today', n: 0 });
});

test('the filter: every word must match, accents and case fold, Indic letters keep their marks, empty means no filter', () => {
  const hays = ['Red-black trees data structures', 'Heaps vs BSTs data structures', 'Café notes reading', 'മലയാളം കുറിപ്പ്', 'कर्म हिंदी'].map(fold);
  assert.equal(filterMask('', hays), null);
  assert.equal(filterMask('   ', hays), null);
  assert.deepEqual([...filterMask('data trees', hays)], [1, 0, 0, 0, 0]);
  assert.deepEqual([...filterMask('DATA', hays)], [1, 1, 0, 0, 0]);
  assert.deepEqual([...filterMask('cafe', hays)], [0, 0, 1, 0, 0]);
  assert.deepEqual([...filterMask('കുറിപ്പ്', hays)], [0, 0, 0, 1, 0]);
  assert.deepEqual([...filterMask('हिंदी', hays)], [0, 0, 0, 0, 1]);
  assert.deepEqual(wordsOf(' A  b '), ['a', 'b']);
});

test('the List: clusters first (biggest first), then newest kept, by title, or soonest due', () => {
  const row = (id, kind, o = {}) => ({ id, kind, title: id, cluster: '', kept: '', due: '', n: 1, ...o });
  const rows = [row('b', 'note', { kept: '2026-12-01' }), row('c1', 'cluster', { n: 3 }), row('a', 'concept', { kept: '2026-12-19', due: '2026-12-25' }), row('c2', 'cluster', { n: 9 }), row('z', 'concept', { kept: '2026-12-20T10:00:00Z', due: '2026-12-21' })];
  assert.deepEqual(sortRows(rows, 'kept').map((r) => r.id), ['c2', 'c1', 'z', 'a', 'b']);
  assert.deepEqual(sortRows(rows, 'title').map((r) => r.id), ['c2', 'c1', 'a', 'b', 'z']);
  assert.deepEqual(sortRows(rows, 'due').map((r) => r.id), ['c2', 'c1', 'z', 'a', 'b']);
  assert.ok(inPreset(rows[0], 'all') && inPreset(rows[0], 'note') && !inPreset(rows[0], 'concept'));
});

// a layout of two topics far apart, `n` memories each (a seeded grid, so the test is the same every time)
function twoTopics(n, extra = {}) {
  const ids = [], xyz = new Float32Array(n * 6), lobe = new Uint16Array(n * 2), weight = new Float32Array(n * 2).fill(0.5), kept = new Float64Array(n * 2).fill(NaN), due = new Uint8Array(n * 2), fade = new Float32Array(n * 2).fill(0.9);
  for (let i = 0; i < n * 2; i++) {
    const k = i < n ? 0 : 1, j = i % n;
    ids.push('p' + i);
    xyz[i * 3] = (k ? 1 : -1) + ((j % 10) - 5) * 0.01; xyz[i * 3 + 1] = 0; xyz[i * 3 + 2] = ((Math.floor(j / 10) % 10) - 5) * 0.01;
    lobe[i] = k;
  }
  return { ids, xyz, lobe, weight, lobes: [{ id: 'a', title: 'Alpha', slot: 1 }, { id: 'b', title: 'Beta', slot: 2 }], kept, due, fade, ...extra };
}

test('the layout: clusters with their counts, every memory sorted into a (slot, brightness) run, the hit grid finds a memory', () => {
  const L = layoutOf(twoTopics(50));
  assert.equal(L.n, 100);
  assert.deepEqual(L.clusters.map((c) => [c.id, c.n, c.slot]), [['a', 50, 1], ['b', 50, 2]]);
  assert.equal(L.starts.length, SLOTS * BUCKETS + 1);
  assert.equal(L.starts[L.starts.length - 1], 100);
  assert.deepEqual([...L.order].sort((a, b) => a - b), Array.from({ length: 100 }, (_, i) => i));
  for (let k = 0; k < SLOTS * BUCKETS; k++) for (let j = L.starts[k]; j < L.starts[k + 1]; j++) assert.equal(L.slot[L.order[j]] * BUCKETS + Math.min(BUCKETS - 1, Math.floor(0.9 * BUCKETS)), k);
  const hit = nearest(L, L.x[17], L.y[17], 0.001);
  assert.equal(hit, 17);
  assert.equal(nearest(L, L.x[17] + 5, L.y[17], 0.001), -1);
  assert.equal(nearest(L, L.x[17], L.y[17], 0.5, (i) => i === 17) !== 17, true);
  assert.equal(clusterAt(L, L.clusters[1].x, L.clusters[1].y), 1);
  assert.equal(clusterAt(L, 99, 99), -1);
  // the topics are pushed apart, a topic's memories pulled in: the two centres are farther apart than the layout's own
  assert.ok(L.clusters[1].x - L.clusters[0].x > 2);
});

test('the layout keeps the due and the kept lists and an archive topic gets no cluster of its own', () => {
  const inp = twoTopics(10);
  inp.due[3] = 1; inp.kept[4] = Date.now(); inp.lobes[1].archive = true;
  const L = layoutOf(inp);
  assert.deepEqual([...L.dueIdx], [3]);
  assert.deepEqual([...L.keptIdx], [4]);
  assert.equal(L.clusters.length, 1);
  assert.equal(L.slot[15], 0);
  assert.equal(L.cl[15], -1);
});

test('an empty brain makes an empty layout, and 2,000 memories lay out and answer a hit in a few milliseconds', () => {
  assert.equal(layoutOf({ ...twoTopics(0), ids: [] }).n, 0);
  const t0 = performance.now(), L = layoutOf(twoTopics(1000));
  let found = 0;
  for (let i = 0; i < 2000; i += 7) if (nearest(L, L.x[i], L.y[i], 1e-3) >= 0) found++;
  assert.equal(L.n, 2000);
  assert.equal(found, Math.ceil(2000 / 7));
  assert.ok(performance.now() - t0 < 500);
});

// ---- the rails (railRows.ts) ----
const RAILS_FULL = {
  week: [{ c: 'a', n: 3 }, { c: 'b', n: 1 }],
  orphans: { n: 5, rows: [{ id: 'o1', to: 'hub' }, { id: 'o2', to: 'secret-hub' }, { id: 'o3' }] },
  gaps: { n: 2, rows: [{ a: 'a', b: 'b', tag: 'x' }, { a: 'a', b: 'c', tag: 'y' }] },
  due: { n: 4, rows: [{ id: 'd1' }, { id: 'd2' }] },
  stubs: { n: 3, rows: [{ id: 'missing-one', n: 2, by: ['o1', 'p1'] }, { id: 'missing-two', n: 2, by: ['p1', 'h1'] }] },
};
const owner = { o1: 'a', o2: 'a', o3: 'b', hub: 'a', 'secret-hub': 'c', d1: 'a', d2: 'c', p1: 'b', h1: 'c' };
const clusterOf = (id) => owner[id];

test('rails: nothing hidden changes nothing but drops a page the dashboard does not show', () => {
  const r = visibleRails(RAILS_FULL, (id) => (id === 'o3' ? undefined : owner[id]), []);
  assert.deepEqual(r.orphans.rows.map((x) => x.id), ['o1', 'o2']);
  assert.equal(r.orphans.n, 4);
  assert.equal(visibleRails(RAILS_FULL, clusterOf, []).week.length, 2);
});

test('rails: a hidden topic is in no list, no suggestion points into it and no missing page cited by it is named', () => {
  const r = visibleRails(RAILS_FULL, clusterOf, ['c']);
  assert.deepEqual(r.orphans.rows, [{ id: 'o1', to: 'hub' }, { id: 'o2' }, { id: 'o3' }]); // o2's suggestion pointed into the hidden topic
  assert.deepEqual(r.due.rows, [{ id: 'd1' }]);
  assert.equal(r.due.n, 3);
  assert.deepEqual(r.gaps.rows, [{ a: 'a', b: 'b', tag: 'x' }]);
  assert.deepEqual(r.stubs.rows.map((x) => x.id), ['missing-one']); // missing-two is cited from a hidden topic's page
  const hiddenA = visibleRails(RAILS_FULL, clusterOf, ['a']);
  assert.deepEqual(hiddenA.week, [{ c: 'b', n: 1 }]);
  assert.ok(!JSON.stringify(hiddenA).includes('"o1"') && !JSON.stringify(hiddenA).includes('"d1"'));
});

test('rails: the first rail with something in it opens, and a snapshot with no rails shows none', () => {
  assert.equal(firstRail(RAILS_FULL), 'week');
  assert.equal(firstRail({ ...RAILS_FULL, week: [] }), 'orphans');
  assert.equal(firstRail({ week: [], orphans: { n: 0, rows: [] }, gaps: { n: 0, rows: [] }, due: { n: 0, rows: [] }, stubs: { n: 0, rows: [] } }), 'week');
  assert.equal(hasRails(undefined), false);
  assert.equal(hasRails({ week: [] }), false);
  assert.equal(hasRails(RAILS_FULL), true);
  assert.equal(countOf(RAILS_FULL, 'wanted'), 3);
  assert.equal(slugWords('binary-search_tree'), 'binary search tree');
});

test('the stage safe margins: 112 above, 88 at the right, 92 for the ask bar; a phone keeps none, the full view a margin all round', () => {
  assert.deepEqual(stageSafe(1152, false), { top: 112, right: 88, bottom: 92, left: 0 });
  assert.deepEqual(stageSafe(430, false), { top: 0, right: 0, bottom: 0, left: 0 });
  assert.deepEqual(stageSafe(1440, true), { top: 24, right: 88, bottom: 24, left: 0 });
});

test('the stage safe margins follow the open chrome: the rails on the left, the card or key on the right, 16 clear, never less than the dock; a phone ignores them', () => {
  assert.deepEqual(stageSafe(1152, false, { left: 336, right: 0 }), { top: 112, right: 88, bottom: 92, left: 352 });
  assert.deepEqual(stageSafe(1152, false, { left: 0, right: 376 }), { top: 112, right: 392, bottom: 92, left: 0 });
  assert.equal(stageSafe(1152, false, { left: 0, right: 40 }).right, 88);
  assert.deepEqual(stageSafe(430, false, { left: 300, right: 300 }), { top: 0, right: 0, bottom: 0, left: 0 });
});
