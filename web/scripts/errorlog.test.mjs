// What the window sends the crash log (web/src/errorlog.ts): the error's type and file:line, never its message.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { crashFields, reportCrash } from '../src/errorlog.ts';

test('a stack gives its type and the first file:line, with the cache-busting query dropped', () => {
  const e = new TypeError('my private note');
  e.stack = 'TypeError: my private note\n    at f (http://127.0.0.1:5/web/next.js?v=abc:12:34)\n    at g (next.js:9:1)';
  assert.deepEqual(crashFields(e), { type: 'TypeError', where: 'next.js:12' });
});

test('a thing that is no Error, or has no frame, is Error at unknown', () => {
  assert.deepEqual(crashFields('boom'), { type: 'Error', where: 'unknown' });
  const e = new Error('x');
  e.stack = '';
  assert.deepEqual(crashFields(e), { type: 'Error', where: 'unknown' });
});

test('reportCrash posts once and a failed post is swallowed', async () => {
  const sent = [];
  reportCrash(new RangeError('m'), (p, b) => { sent.push([p, b.type]); return Promise.reject(new Error('down')); });
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(sent, [['/api/crashlog', 'RangeError']]);
});
