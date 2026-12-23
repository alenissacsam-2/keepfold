// The shared Intl formatters (src/i18n.ts): made once per locale and options, and the strings they give are the ones a fresh formatter gives.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { dateFormat, fmt, relativeFormat } from '../src/i18n.ts';

test('a formatter is made once for the same locale and options, and again for different ones', () => {
  const a = dateFormat({ weekday: 'short', timeZone: 'UTC' }, 'en-GB');
  assert.equal(dateFormat({ weekday: 'short', timeZone: 'UTC' }, 'en-GB'), a);
  assert.notEqual(dateFormat({ weekday: 'long', timeZone: 'UTC' }, 'en-GB'), a);
  assert.notEqual(dateFormat({ weekday: 'short', timeZone: 'UTC' }, 'hi-IN'), a);
  assert.equal(relativeFormat({ numeric: 'auto' }, 'en-GB'), relativeFormat({ numeric: 'auto' }, 'en-GB'));
});

test('the cached formatters give the same text as a fresh one', () => {
  const opts = { day: 'numeric', month: 'short', timeZone: 'UTC' };
  const at = Date.UTC(2026, 11, 22, 10, 30);
  assert.equal(fmt.date(at, opts), fmt.date(at, opts));
  assert.equal(fmt.date(at, opts), new Intl.DateTimeFormat('en-GB-u-nu-latn', opts).format(at));
  assert.equal(fmt.date('not a date', opts), '');
  assert.equal(fmt.num(1234567.5), new Intl.NumberFormat('en-GB-u-nu-latn').format(1234567.5));
  assert.equal(fmt.num(0.5, { style: 'percent' }), new Intl.NumberFormat('en-GB-u-nu-latn', { style: 'percent' }).format(0.5));
  assert.equal(relativeFormat({ numeric: 'auto' }, 'en-GB').format(-1, 'day'), new Intl.RelativeTimeFormat('en-GB', { numeric: 'auto' }).format(-1, 'day'));
});
