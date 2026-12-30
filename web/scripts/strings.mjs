// The string extractor (G19). Reads web/src, finds every t / tn / tc / tr call that comes from i18n.ts,
// and writes the keys to ../src/keepfold/assets/i18n/keys.json: key -> { where, files, plural }.
//   npm run strings                      write keys.json (fails on a bad call)
//   npm run strings:check                fail when keys.json is not what a fresh run writes
//   npm run strings -- --report          list the literals that are not wrapped (JSX text, text attributes); exit 0
//   npm run strings -- --strict          the same list; exit 1 when it is not empty
//   npm run strings -- --rename "old" "new"   rename a key in every language file (a typo fix that keeps the meaning)
// Test hooks: --src DIR (default web/src), --out FILE, --lang-dir DIR, --allow FILE (default strings-allow.json).
// Allowed literals (strings-allow.json): { "src/file.tsx": ["exact text", ...], "*": [...], "_not_shown": [...] }.
// Key rules (plan 2.2): the first text argument is a string literal; ' | ' is reserved for plurals, '::' for
// context keys; a placeholder is {letters}, a literal brace is {{ or }}.
// shortcut: a call counts when its name was imported from an i18n module; a local variable that shadows it is not seen.
import { existsSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative, resolve } from 'node:path';
import { parseAst } from 'vite';

const argv = process.argv.slice(2);
const opt = (name, dflt) => { const i = argv.indexOf(name); return i < 0 ? dflt : argv[i + 1]; };
const here = (p) => fileURLToPath(new URL(p, import.meta.url));
const SRC = resolve(opt('--src', here('../src')));
const OUT = resolve(opt('--out', here('../../src/keepfold/assets/i18n/keys.json')));
const LANG_DIR = resolve(opt('--lang-dir', here('../../src/keepfold/assets/i18n')));
const ALLOW = resolve(opt('--allow', here('./strings-allow.json')));
// the three pages (vite.config.ts): the entry files, and so which keys each page is sent
const ENTRIES = { app: 'main.tsx', dash: 'dash.tsx', capture: 'capture.ts' };
const CALLS = new Set(['t', 'tn', 'tc', 'tr']);
const PROSE = true; // the sentences outside JSX count too (plan 8.1)
const TEXT_ATTRS = new Set(['title', 'alt', 'placeholder', 'aria-label', 'aria-description', 'aria-roledescription', 'aria-valuetext', 'word', 'label', 'detail', 'help', 'heading', 'caption', 'hint', 'description', 'tooltip', 'text', 'summary', 'sub', 'right']);

const posix = (p) => p.replaceAll('\\', '/');
const walk = (d) => readdirSync(d, { withFileTypes: true }).flatMap((e) =>
  e.isDirectory() ? walk(join(d, e.name)) : /\.tsx?$/.test(e.name) && e.name !== 'i18n.ts' ? [join(d, e.name)] : []);

const files = walk(SRC).sort();
const parsed = new Map(); // abs path -> { ast, code }
const errors = [];
for (const f of files) {
  const code = readFileSync(f, 'utf8');
  try { parsed.set(f, { ast: parseAst(code, { lang: f.endsWith('x') ? 'tsx' : 'ts' }, f), code }); }
  catch (e) { errors.push(`${posix(relative(SRC, f))}: parse failed: ${String(e.message).split('\n')[0]}`); }
}

const kids = (n) => Object.values(n).flatMap((v) => (Array.isArray(v) ? v : [v])).filter((v) => v && typeof v === 'object' && typeof v.type === 'string');
function visit(n, fn) { fn(n); for (const k of kids(n)) visit(k, fn); }
const lineOf = (code, at) => code.slice(0, at).split('\n').length;
const rel = (f) => posix(relative(SRC, f));

// ---- which page reaches which file (the import graph from each entry) ----
function importsOf(f) {
  const out = [];
  visit(parsed.get(f).ast, (n) => {
    const s = n.source;
    if (['ImportDeclaration', 'ExportAllDeclaration', 'ExportNamedDeclaration', 'ImportExpression'].includes(n.type) && s?.type === 'Literal' && String(s.value).startsWith('.')) {
      const base = resolve(dirname(f), s.value);
      const hit = [base, base + '.ts', base + '.tsx', join(base, 'index.ts'), join(base, 'index.tsx')].find((p) => parsed.has(p));
      if (hit) out.push(hit);
    }
  });
  return out;
}
const reach = {}; // abs path -> Set of page names
for (const [page, entry] of Object.entries(ENTRIES)) {
  const start = resolve(SRC, entry);
  if (!parsed.has(start)) continue;
  const seen = new Set([start]), todo = [start];
  while (todo.length) for (const g of importsOf(todo.pop())) if (!seen.has(g)) { seen.add(g); todo.push(g); }
  for (const f of seen) (reach[f] ||= new Set()).add(page);
}

// ---- the keys ----
const lit = (n) => (n?.type === 'Literal' && typeof n.value === 'string' ? n.value
  : n?.type === 'TemplateLiteral' && !n.expressions.length ? n.quasis[0].value.cooked : null);

function badText(s, tag) {
  if (s.includes(' | ')) return `${tag}: ' | ' is reserved for plurals`;
  if (s.includes('::')) return `${tag}: '::' is reserved for context keys` + (tag === 'tc()' ? '' : ' (use tc)');
  if (/[{}]/.test(s.replace(/\{\{|\}\}|\{[A-Za-z]+\}/g, ''))) return `${tag}: a placeholder is {letters}; a literal brace is {{ or }}`;
  return '';
}

const keys = new Map(); // key -> { where:Set, files:Set, plural }
for (const [f, { ast, code }] of parsed) {
  const local = new Map(); // local name -> t | tn | tc | tr
  visit(ast, (n) => {
    if (n.type !== 'ImportDeclaration' || !/(^|\/)i18n(\.ts)?$/.test(String(n.source.value))) return;
    for (const s of n.specifiers) {
      if (s.type === 'ImportSpecifier' && CALLS.has(s.imported.name ?? s.imported.value)) local.set(s.local.name, s.imported.name ?? s.imported.value);
      else if (s.type === 'ImportNamespaceSpecifier') errors.push(`${rel(f)}:${lineOf(code, n.start)}: import { t, tn, tc, tr } by name, not * as ${s.local.name}`);
    }
  });
  if (!local.size) continue;
  visit(ast, (n) => {
    if (n.type !== 'CallExpression' || n.callee.type !== 'Identifier' || !local.has(n.callee.name)) return;
    const fn = local.get(n.callee.name), at = `${rel(f)}:${lineOf(code, n.start)}`, tag = `${fn}()`;
    const idx = { t: [0], tr: [0], tc: [0, 1], tn: [1, 2] }[fn];
    const parts = idx.map((i) => lit(n.arguments[i]));
    if (parts.includes(null)) return void errors.push(`${at}: ${tag} needs string literals for its text (found a non-literal or a missing argument)`);
    let key, plural = false;
    if (fn === 'tc') {
      if (!/^[a-z]+$/.test(parts[0])) return void errors.push(`${at}: tc() context must be a short lowercase word, got "${parts[0]}"`);
      key = `${parts[0]}::${parts[1]}`;
      const bad = badText(parts[1], tag);
      if (bad) return void errors.push(`${at}: ${bad}`);
    } else {
      const bad = parts.map((p) => badText(p, tag)).find(Boolean);
      if (bad) return void errors.push(`${at}: ${bad}`);
      key = fn === 'tn' ? parts.join(' | ') : parts[0];
      plural = fn === 'tn';
    }
    if (!reach[f]) return void errors.push(`${at}: ${rel(f)} is not reached from ${Object.values(ENTRIES).join(', ')}`);
    const e = keys.get(key) ?? { where: new Set(), files: new Set(), plural };
    if (e.plural !== plural) errors.push(`${at}: "${key}" is used as a plural and as a plain string`);
    reach[f].forEach((p) => e.where.add(p));
    e.files.add('src/' + rel(f));
    keys.set(key, e);
  });
}

const order = Object.keys(ENTRIES);
const table = Object.fromEntries([...keys.keys()].sort().map((k) => {
  const e = keys.get(k);
  return [k, { where: order.filter((p) => e.where.has(p)), files: [...e.files].sort(), plural: e.plural }];
}));
const keysJson = JSON.stringify(table, null, 2) + '\n';

// ---- the literal lint: JSX text and text attributes that are not wrapped ----
const hasLetter = (s) => /\p{L}/u.test(s);
const leaves = (n) => { // the string literals a value can show: through ?:, && / || and ??
  if (!n) return [];
  if (n.type === 'ConditionalExpression') return [...leaves(n.consequent), ...leaves(n.alternate)];
  if (n.type === 'LogicalExpression') return leaves(n.right);
  if (n.type === 'ParenthesizedExpression') return leaves(n.expression);
  if (n.type === 'TemplateLiteral') return [n.quasis.map((q) => q.value.cooked).join('{}')];
  const s = lit(n);
  return s === null ? [] : [s];
};
function lint() {
  const allow = existsSync(ALLOW) ? JSON.parse(readFileSync(ALLOW, 'utf8')) : {};
  const found = [], inAttr = new Set(); // an attribute's own {...} is read with the attribute
  for (const [f, { ast, code }] of parsed) {
    const ok = new Set([...(allow['*'] ?? []), ...(allow._not_shown ?? []), ...(allow['src/' + rel(f)] ?? [])]);
    if (PROSE) for (const l of prose(f, ast, code, ok)) found.push(l);
    const add = (n, kind, text) => {
      const t = text.replace(/\s+/g, ' ').trim();
      if (hasLetter(t) && !ok.has(t)) found.push(`${rel(f)}:${lineOf(code, n.start)}: ${kind} "${t}"`);
    };
    visit(ast, (n) => {
      if (n.type === 'JSXText') add(n, 'text', n.value);
      else if (n.type === 'JSXExpressionContainer' && !inAttr.has(n)) leaves(n.expression).forEach((s) => add(n, 'text', s));
      else if (n.type === 'JSXAttribute' && n.name.type === 'JSXIdentifier' && TEXT_ATTRS.has(n.name.name)) {
        const v = n.value;
        inAttr.add(v);
        (v?.type === 'JSXExpressionContainer' ? leaves(v.expression) : leaves(v)).forEach((s) => add(n, n.name.name, s));
      }
    });
  }
  return found;
}

// ---- prose literals outside JSX (plan 8.1): a string or template that reads as a sentence, not wrapped in t/tn/tc/tr ----
// Not text the user reads: console and Error arguments, imports, object keys, comparisons, DOM and string method arguments, fetch and API paths.
const QUIET_CALLS = new Set(['fetch', 'querySelector', 'querySelectorAll', 'closest', 'matches', 'getElementById', 'getAttribute', 'setAttribute', 'hasAttribute',
  'removeAttribute', 'addEventListener', 'removeEventListener', 'includes', 'startsWith', 'endsWith', 'indexOf', 'test', 'replace', 'replaceAll', 'split', 'match', 'getItem', 'setItem',
  'removeItem', 'matchMedia', 'dispatchEvent', 'createElement', 'add', 'has', 'delete', 'get', 'set', 'push', 'join', 'padStart', 'padEnd', 'localeCompare', 'toLocaleString', 'format',
  'RegExp', 'api', 'dapi', 'post', 'job', 'Error', 'TypeError', 'Date', 'CustomEvent', 'Event', 'URL', 'Intl']);
const calleeName = (c) => (c?.type === 'Identifier' ? c.name : c?.type === 'MemberExpression' && !c.computed ? c.property.name : c?.type === 'MemberExpression' ? '' : '');
const isProse = (t) => /\p{L}/u.test(t) && /\s/.test(t.trim()) && /^[A-Z]|[.?!:]$/.test(t.trim()) && !/^\/|:\/\//.test(t.trim());
function prose(f, ast, code, ok) {
  const out = [];
  const go = (n, par, anc) => {
    const text = n.type === 'Literal' && typeof n.value === 'string' ? n.value : n.type === 'TemplateLiteral' ? n.quasis.map((q) => q.value.cooked).join('{}') : null;
    if (text !== null && !anc.some((a) => a.type === 'ImportDeclaration' || a.type === 'ExportNamedDeclaration' && a.source || a.type === 'JSXAttribute' || a.type === 'TSLiteralType' || a.type === 'TSTypeAnnotation')) {
      const quiet = (par?.type === 'CallExpression' || par?.type === 'NewExpression') && (CALLS.has(calleeName(par.callee)) || QUIET_CALLS.has(calleeName(par.callee)) || calleeName(par.callee) === 'log' || par.callee?.object?.name === 'console')
        || par?.type === 'ThrowStatement' || par?.type === 'SwitchCase' || par?.type === 'TaggedTemplateExpression' || par?.type === 'ExpressionStatement' // 'use strict' and a lone string
        || par?.type === 'BinaryExpression' && ['===', '!==', '==', '!=', 'in'].includes(par.operator)
        || par?.type === 'Property' && par.key === n && !par.computed || par?.type === 'MemberExpression' && par.computed || par?.type === 'MethodDefinition';
      const t = text.replace(/\s+/g, ' ').trim();
      if (!quiet && isProse(t) && !ok.has(t)) out.push(`${rel(f)}:${lineOf(code, n.start)}: prose "${t}"`);
    }
    for (const k of kids(n)) go(k, n, [...anc, n]);
  };
  go(ast, null, []);
  return out;
}

// ---- --rename "old" "new" over the language files ----
function rename(oldKey, newKey) {
  const langs = readdirSync(LANG_DIR).filter((n) => n.endsWith('.json') && !['keys.json', 'glossary.json'].includes(n)).sort();
  const plans = [];
  for (const n of langs) {
    const p = join(LANG_DIR, n), obj = JSON.parse(readFileSync(p, 'utf8'));
    if (!(oldKey in obj)) { console.log(`${n}: no "${oldKey}", skipped`); continue; }
    if (newKey in obj) { console.error(`${n}: "${newKey}" already exists`); process.exit(1); }
    plans.push([p, Object.fromEntries(Object.entries(obj).map(([k, v]) => [k === oldKey ? newKey : k, v]))]);
  }
  for (const [p, obj] of plans) { writeFileSync(p, JSON.stringify(obj, null, 2) + '\n'); console.log(`${posix(relative(LANG_DIR, p))}: renamed`); }
  console.log('Now run npm run strings (the English text in the source changed with the key).');
}

// ---- main ----
if (argv.includes('--rename')) {
  const i = argv.indexOf('--rename');
  if (argv.length < i + 3) { console.error('usage: --rename "old" "new"'); process.exit(1); }
  rename(argv[i + 1], argv[i + 2]);
} else {
  for (const e of errors) console.error(e);
  let bad = errors.length > 0;
  if (argv.includes('--report') || argv.includes('--strict')) {
    const found = lint();
    for (const l of found) console.log(l);
    console.log(`unwrapped literals: ${found.length}`);
    if (argv.includes('--strict') && found.length) bad = true;
  } else if (argv.includes('--check')) {
    const cur = existsSync(OUT) ? readFileSync(OUT, 'utf8') : '';
    if (!bad && cur !== keysJson) { console.error('keys.json is stale. Run npm run strings in web/ and commit.'); bad = true; }
    else if (!bad) console.log(`keys.json is current (${keys.size} keys).`);
  } else if (!bad) {
    writeFileSync(OUT, keysJson);
    console.log(`${keys.size} keys written to ${posix(relative(process.cwd(), OUT))}`);
  }
  if (bad) process.exitCode = 1;
}
