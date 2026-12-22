// The retry and recovery rules of the app's request path (web/src/retry.ts): how often, how long between, and when the app is back.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { RETRY_MS, WATCH_MS, watchUntilBack, withRetry } from '../src/retry.ts';

// a clock that only records: sleeping takes no real time
const clock = () => {
  const waits = [];
  return { waits, sleep: (ms) => { waits.push(ms); return Promise.resolve(); } };
};
// an async function that fails `n` times, then answers
const flaky = (n) => {
  let calls = 0;
  return { calls: () => calls, send: async () => { calls++; if (calls <= n) throw new TypeError('Failed to fetch'); return 'ok'; } };
};

test('a failed request is tried again after 250, 750 and 1500 ms', () => {
  assert.deepEqual(RETRY_MS, [250, 750, 1500]);
});

test('a request that fails twice and then answers returns the answer, after two waits', async () => {
  const c = clock(), f = flaky(2);
  assert.equal(await withRetry(f.send, c.sleep), 'ok');
  assert.equal(f.calls(), 3);
  assert.deepEqual(c.waits, [250, 750]);
});

test('a request that never answers is sent four times (one try, three retries) and then throws', async () => {
  const c = clock(), f = flaky(99);
  await assert.rejects(withRetry(f.send, c.sleep), TypeError);
  assert.equal(f.calls(), 4);
  assert.deepEqual(c.waits, [250, 750, 1500]);
});

test('no delays means no retry: a POST or a quiet probe fails at once', async () => {
  const c = clock(), f = flaky(1);
  await assert.rejects(withRetry(f.send, c.sleep, []), TypeError);
  assert.equal(f.calls(), 1);
  assert.deepEqual(c.waits, []);
});

test('onFail runs once for each failure that will be retried, not for the last', async () => {
  const c = clock();
  let seen = 0;
  await assert.rejects(withRetry(flaky(99).send, c.sleep, RETRY_MS, () => seen++));
  assert.equal(seen, 3);
});

test('a first try that answers neither waits nor calls onFail', async () => {
  const c = clock();
  let seen = 0;
  assert.equal(await withRetry(flaky(0).send, c.sleep, RETRY_MS, () => seen++), 'ok');
  assert.deepEqual(c.waits, []);
  assert.equal(seen, 0);
});

test('a gone app is asked every 5 s and onBack runs once, when it answers', async () => {
  const c = clock();
  const answers = [false, false, true];
  let back = 0;
  watchUntilBack(async () => answers.shift(), c.sleep, () => back++);
  await new Promise((r) => setImmediate(r));
  assert.equal(back, 1);
  assert.deepEqual(c.waits, [WATCH_MS, WATCH_MS, WATCH_MS]);
  assert.deepEqual(answers, []); // it stopped asking once the app answered
});

test('the watch stops when told to: no later probe and no onBack', async () => {
  let release;
  const gate = new Promise((r) => (release = r));
  let probes = 0, back = 0;
  const stop = watchUntilBack(async () => { probes++; return true; }, () => gate, () => back++);
  stop();
  release();
  await new Promise((r) => setImmediate(r));
  assert.equal(probes, 0);
  assert.equal(back, 0);
});
