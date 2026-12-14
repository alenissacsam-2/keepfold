// Runs web/src/i18n.ts under node against fake #strings blocks; prints the results as JSON (test_web_i18n.py).
import { pathToFileURL } from 'node:url';
const url = pathToFileURL(process.argv[2]).href;
let v = 0;
async function load(block) {
  const warns = [], warn = console.warn;
  console.warn = (...a) => warns.push(String(a[0]));
  globalThis.document = { getElementById: () => (block === undefined ? null : { textContent: typeof block === 'string' ? block : JSON.stringify(block) }) };
  const m = await import(url + '?v=' + v++);
  console.warn = warn;
  return { m, warns };
}
const M = (code, locale, dir = 'ltr', script = 'latin') => ({ code, locale, dir, script, name: code, english: code });
const out = {};

// English: the key is the text; placeholders, braces, numbers
let { m, warns } = await load({ '@meta': M('en', 'en-GB') });
out.en = {
  warns: warns.length, lang: m.lang(), dir: m.meta().dir,
  t: [m.t('Hello'), m.t('Hi {name}', { name: 'Ann' }), m.t('{n} left', { n: 1234567 }), m.t('Keep {x} and {{braces}}'), m.t('Open', { unused: 1 })],
  tc: [m.tc('button', 'Open'), m.tc('noun', 'Hi {a}', { a: 'b' })],
  tn: [0, 1, 2, 1234].map((n) => m.tn(n, '{n} page', '{n} pages')),
  numbers: [m.fmt.num(1234567.891), m.fmt.num(0.5, { style: 'percent' })],
  date: m.fmt.date('2026-03-05T12:00:00Z', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }),
};

// an absent block, a broken block, a block that is not an object: English and one warning each
out.broken = [];
for (const b of [undefined, '{not json', '[1,2]', 'null']) {
  ({ m, warns } = await load(b));
  out.broken.push({ warns: warns.length, lang: m.lang(), t: m.t('Hi {a}', { a: 1 }), tn: m.tn(1, 'a', 'b'), locale: m.meta().locale });
}

// Hindi: one for 0 and 1; context keys; Indian grouping; Latin digits; a plural entry with no `one` form
const hi = { '@meta': M('hi', 'hi-IN', 'ltr', 'indic'), 'Save': 'सहेजें', 'button::Open': 'खोलें',
  '{n} page | {n} pages': { one: 'ONE {n}', other: 'OTHER {n}' }, '{n} file | {n} files': { other: 'सब {n}' },
  'Press {key} to save': '{key} दबाएँ', 'Weird': { other: 'x' } };
({ m, warns } = await load(hi));
out.hi = {
  warns: warns.length, lang: m.lang(), script: m.meta().script,
  t: [m.t('Save'), m.t('Open'), m.t('Unknown {a}', { a: 2 }), m.t('Weird')],
  tc: [m.tc('button', 'Open'), m.tc('tab', 'Open')],
  tn: [0, 1, 2, 100000].map((n) => m.tn(n, '{n} page', '{n} pages')),
  tnOnlyOther: [1, 5].map((n) => m.tn(n, '{n} file', '{n} files')),
  tnMissing: [1, 2].map((n) => m.tn(n, '{n} note', '{n} notes')),
  num: m.fmt.num(1234567.891), date: m.fmt.date('2026-03-05T12:00:00Z', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }),
  tr: m.tr('Press {key} to save', { key: { kind: 'kbd' } }), trEn: m.tr('Hello {a}', { a: 'there' }),
};

// Malayalam: one only for 1
({ m, warns } = await load({ '@meta': M('ml', 'ml-IN', 'ltr', 'indic'), '{n} page | {n} pages': { one: 'ONE {n}', other: 'OTHER {n}' } }));
out.ml = { tn: [0, 1, 2].map((n) => m.tn(n, '{n} page', '{n} pages')), num: m.fmt.num(1234567.891),
  date: m.fmt.date('2026-03-05T12:00:00Z', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }) };

// Chinese: no plural split, so every count takes `other`
({ m, warns } = await load({ '@meta': M('zh', 'zh-CN', 'ltr', 'cjk'), '{n} page | {n} pages': { other: '{n} 页' } }));
out.zh = { tn: [0, 1, 2].map((n) => m.tn(n, '{n} page', '{n} pages')), num: m.fmt.num(1234567.891), dir: m.meta().dir };

// a bad locale in @meta falls back to en-GB instead of throwing
({ m, warns } = await load({ '@meta': M('xx', 'not a locale') }));
out.badLocale = { n: m.fmt.num(1234.5), lang: m.lang(), warns: warns.length };

// tr: string and node placeholders, an unknown name, literal braces
({ m } = await load({ '@meta': M('en', 'en-GB') }));
const node = { kind: 'kbd' };
const flat = (a) => a.map((x) => (typeof x === 'string' ? x : x.type === 'frag' ? '<' + x.props.children.kind + '>' : String(x))).join('');
out.tr = {
  nodes: flat(m.tr('Press {key} to save', { key: node })), strings: flat(m.tr('Hi {a} and {b}', { a: 'A', b: 7 })),
  unknown: flat(m.tr('A {x} B', {})), braces: flat(m.tr('{{a}} {k}', { k: 'Z' })),
  wrapped: m.tr('Press {key} to save', { key: node }).filter((x) => typeof x !== 'string').map((x) => [x.type, x.props.children === node]),
  only: m.tr('{k}', { k: node }).length,
};

// fmt.ago: the cut-offs of ago.ts, words from ICU
const ago = async (block) => { ({ m } = await load(block)); const now = Date.now(); const d = (days) => { const x = new Date(); x.setDate(x.getDate() - days); return x.toISOString(); };
  return { today: m.fmt.ago(new Date().toISOString()), yest: m.fmt.ago(d(1)), three: m.fmt.ago(d(3)), ten: m.fmt.ago(d(10)), tenHours: m.fmt.ago(d(10), true),
    h5: m.fmt.ago(new Date(now - 5 * 36e5).toISOString(), true), h0: m.fmt.ago(new Date(now - 60e3).toISOString(), true),
    d2h: m.fmt.ago(d(2), true), bad: m.fmt.ago('nonsense'), badDate: m.fmt.date('nonsense', {}) }; };
out.ago = await ago({ '@meta': M('en', 'en-GB') });
out.agoHi = await ago({ '@meta': M('hi', 'hi-IN', 'ltr', 'indic') });
// langOf: the script of user text (G19 A1)
out.langOf = ['Hello, this is a note', 'यह एक हिंदी वाक्य है', 'ഇത് ഒരു മലയാളം വാക്യമാണ്', 'यह एक छोटा सा नोट है और यह note और test', '这是一个中文句子', '123 !!', ''].map((x) => m.langOf(x) ?? null);
console.log(JSON.stringify(out));
