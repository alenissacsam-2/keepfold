// The answer queue (answerQueue.ts) that Needs you and Home share: the question goes at once, the POSTs run one after another in the
// order of the clicks, the list is asked once after the last, and a failed answer brings its question back.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { answerQueue } from '../src/answerQueue.ts';

// Wait for the queue's own end state, not a wall-clock guess: a loaded CPU stretches every timer, so a fixed tick flakes.
async function until(done, limitMs = 10000) {
  for (const t0 = Date.now(); !done(); await tick(5)) if (Date.now() - t0 > limitMs) assert.fail('the queue did not settle');
}
// A drain is over once `saving` has gone off twice (after the POSTs, then after the list refresh).
const settled = (log) => until(() => log.saving.filter((on) => !on).length >= 2);
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));

function rig({ fail = [], delay = 50, hold = 0 } = {}) {
  const log = { saving: [], started: [], ended: [], views: 0, drawn: 0, shown: [], restored: [], said: [], undos: [] };
  const q = answerQueue({
    post: async (path) => {
      log.started.push(path);
      await tick(delay);
      if (fail.includes(path)) return null;
      log.ended.push(path);
      return { ok: true };
    },
    view: async () => { log.views += 1; return { today: [] }; },
    saved: '{n} answers saved.',
    ok: (text) => log.said.push(text),
    show: (cx, view, release) => { log.shown.push(view); release(); },
    restored: (ids) => log.restored.push(ids),
    drawn: () => { log.drawn += 1; },
    saving: (on) => log.saving.push(on),
    holdMs: () => hold,
    // the Undo toast: `close` is it going (its time, x, another toast, or the queue closing it); `click` is the Undo button, which closes it after
    undo: (said, undo, closed, ms) => {
      const u = { said, ms, open: true, close: () => { if (u.open) { u.open = false; closed(); } }, click: () => { undo(); u.close(); } };
      log.undos.push(u);
      return u.close;
    },
  });
  return { q, log };
}

test('two quick answers leave at once, their POSTs run in order, the list is asked once', async () => {
  const { q, log } = rig();
  q.enqueue({ cx: {}, ids: ['a'], path: '/a', body: {}, said: 'A done.' }, true);
  q.enqueue({ cx: {}, ids: ['b'], path: '/b', body: {}, said: 'B done.' }, true);
  assert.deepEqual([...q.answered], ['a', 'b']); // both gone before any POST ended
  assert.deepEqual(q.open([{ id: 'a' }, { id: 'b' }, { id: 'c' }]), [{ id: 'c' }]);
  assert.equal(log.ended.length, 0);
  assert.deepEqual(log.started, ['/a']); // the second waits for the first
  await until(() => log.said.length > 0 && q.answered.size === 0);
  assert.deepEqual(log.started, ['/a', '/b']);
  assert.deepEqual(log.ended, ['/a', '/b']);
  assert.equal(log.views, 1);
  assert.equal(q.answered.size, 0); // let go once the list is drawn
  assert.deepEqual(log.said, ['2 answers saved.']); // answers that finish together share one toast
});

test('a failed answer brings its question back and the others still go', async () => {
  const { q, log } = rig({ fail: ['/a'] });
  q.enqueue({ cx: {}, ids: ['a'], path: '/a', body: {} , said: 'A done.' }, true);
  q.enqueue({ cx: {}, ids: ['b'], path: '/b', body: {}, said: 'B done.' }, true);
  await settled(log);
  assert.deepEqual(log.restored, [['a']]);
  assert.deepEqual(log.ended, ['/b']);
  assert.equal(q.answered.has('a'), false);
});

test('saving is on from the first answer until the last POST has answered, and off after a failure too', async () => {
  const { q, log } = rig({ fail: ['/a'] });
  q.enqueue({ cx: {}, ids: ['a'], path: '/a', body: {} }, true);
  q.enqueue({ cx: {}, ids: ['b'], path: '/b', body: {} }, true);
  assert.equal(log.saving.at(0), true);
  assert.equal(log.saving.includes(false), false); // still on while the POSTs run
  await settled(log);
  assert.equal(log.saving.at(-1), false);
  assert.equal(log.saving.lastIndexOf(true) < log.saving.lastIndexOf(false), true);
});

test('a held answer sends nothing, and Undo puts its card back', async () => {
  const { q, log } = rig({ hold: 200 });
  q.enqueue({ cx: {}, ids: ['a'], path: '/a', body: {}, said: 'A done.', hold: true }, true);
  assert.deepEqual([...q.answered], ['a']); // the card is gone at once
  assert.equal(log.undos.length, 1);
  assert.equal(log.undos[0].said, 'A done.');
  log.undos[0].click();
  assert.equal(q.answered.size, 0); // back in its place
  assert.deepEqual(log.restored, [['a']]);
  await tick(300);
  assert.deepEqual(log.started, []); // nothing was ever sent
  assert.equal(log.views, 0);
  assert.deepEqual(log.said, []);
});

test('a held answer waits for as long as its toast stays (hovered, say) and is sent when the toast closes', async () => {
  const { q, log } = rig({ hold: 200 });
  q.enqueue({ cx: {}, ids: ['a'], path: '/a', body: {}, said: 'A done.', hold: true }, true);
  await tick(400); // longer than the hold: the queue has no timer of its own
  assert.deepEqual(log.started, []);
  log.undos[0].click(); // so Undo still works
  assert.deepEqual(log.restored, [['a']]);
  q.enqueue({ cx: {}, ids: ['b'], path: '/b', body: {}, said: 'B done.', hold: true }, true);
  log.undos[1].close(); // the toast goes on its own
  await until(() => log.ended.length > 0);
  assert.deepEqual(log.ended, ['/b']);
  assert.deepEqual(log.said, []); // said once, by the Undo toast
});

test('a new answer sends the held one at once and closes its Undo toast; a held card stays gone while another answer refreshes the list', async () => {
  const { q, log } = rig({ hold: 5000 });
  q.enqueue({ cx: {}, ids: ['a'], path: '/a', body: {}, hold: true }, true);
  q.enqueue({ cx: {}, ids: ['b'], path: '/b', body: {}, hold: true }, true);
  assert.equal(log.undos[0].open, false); // a is sent, so its Undo is gone
  await until(() => log.views > 0); // a ended and its list was drawn
  assert.deepEqual(log.ended, ['/a']); // b is still held
  assert.deepEqual([...q.answered], ['b']); // the refresh after a did not give b's card back
  log.undos[1].click();
  assert.deepEqual(log.restored, [['b']]);
});

test('a screen without Undo posts a hold answer at once', async () => {
  const { q, log } = rig({ hold: 0 });
  q.enqueue({ cx: {}, ids: ['a'], path: '/a', body: {}, said: 'A done.', hold: true }, true);
  await until(() => log.said.length > 0);
  assert.deepEqual(log.ended, ['/a']);
  assert.deepEqual(log.said, ['A done.']);
});
