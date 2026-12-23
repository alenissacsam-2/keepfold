import { Fragment, createElement, type ReactNode } from 'react';

// The string runtime (G19). The page carries its language table in <script type="application/json" id="strings">:
// {"@meta": {...}, "<English text>": "<translation>" | {"one": ..., "other": ...}}. English needs no entries, the key
// is the text. Read once on load (a language switch reloads the page). An absent or broken block means English.
// No network, no markup from strings, no style element: values are plain text, `tr` swaps placeholders for nodes.
type Plural = Partial<Record<Intl.LDMLPluralRule, string>>;
export type Meta = { code: string; name: string; english: string; locale: string; dir: string; script: string; [k: string]: unknown };

const ENGLISH: Meta = { code: 'en', name: 'English', english: 'English', locale: 'en-GB', dir: 'ltr', script: 'latin' };
const table = new Map<string, string | Plural>();
let META: Meta = ENGLISH;

try {
  const el = typeof document === 'undefined' ? null : document.getElementById('strings');
  if (!el) throw new Error('no #strings block');
  const block = JSON.parse(el.textContent ?? '');
  if (!block || typeof block !== 'object' || Array.isArray(block)) throw new Error('#strings is not an object');
  const { '@meta': m, ...rest } = block;
  META = { ...ENGLISH, ...m };
  for (const [k, v] of Object.entries(rest)) if (typeof v === 'string' || (v && typeof v === 'object')) table.set(k, v as string | Plural);
} catch (e) {
  console.warn('Keepfold: no usable #strings block, showing English.', e);
  table.clear();
  META = ENGLISH;
}

// digits stay Latin in every language (the redesign sets tabular Latin figures)
const tag = (l: string) => { try { return Intl.getCanonicalLocales(l + '-u-nu-latn')[0]; } catch { return ENGLISH.locale + '-u-nu-latn'; } };
const LOC = tag(META.locale);

export const lang = (): string => META.code;
export const meta = (): Meta => META;

// Making an Intl formatter costs about as much as formatting a row of a list, so each is made once per locale and options.
const made = new Map<string, unknown>();
function once<T>(kind: string, loc: string, opts: object | undefined, make: () => T): T {
  const key = `${kind}|${loc}|${opts ? JSON.stringify(opts) : ''}`;
  let v = made.get(key) as T | undefined;
  if (!v) made.set(key, (v = make()));
  return v;
}
/** The shared formatters: the page's locale unless one is given. */
export const dateFormat = (opts: Intl.DateTimeFormatOptions, loc = LOC) => once('date', loc, opts, () => new Intl.DateTimeFormat(loc, opts));
export const relativeFormat = (opts: Intl.RelativeTimeFormatOptions, loc = LOC) => once('rel', loc, opts, () => new Intl.RelativeTimeFormat(loc, opts));
const num = (n: number, opts?: Intl.NumberFormatOptions): string => once('num', LOC, opts, () => new Intl.NumberFormat(LOC, opts)).format(n);
const MARK = /\{\{|\}\}|\{([A-Za-z]+)\}/g; // {{ and }} are literal braces; {name} is a placeholder

function fill(text: string, vars?: Record<string, unknown>): string {
  return text.replace(MARK, (m, name?: string) => {
    if (!name) return m[0];
    const v = vars?.[name];
    return v === undefined ? m : typeof v === 'number' ? num(v) : String(v);
  });
}

const plain = (key: string, fallback: string): string => { const v = table.get(key); return typeof v === 'string' ? v : fallback; };

export const t = (text: string, vars?: Record<string, unknown>): string => fill(plain(text, text), vars);

export const tc = (ctx: string, text: string, vars?: Record<string, unknown>): string => fill(plain(`${ctx}::${text}`, text), vars);

let rules: Intl.PluralRules | undefined;
export function tn(n: number, one: string, other: string, vars?: Record<string, unknown>): string {
  const v = table.get(`${one} | ${other}`);
  const form = v && typeof v === 'object' ? (v[(rules ??= new Intl.PluralRules(LOC)).select(n)] ?? v.other) : undefined;
  return fill(form ?? (n === 1 ? one : other), { ...vars, n });
}

export function tr(text: string, nodes: Record<string, ReactNode>): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0, i = 0;
  const s = plain(text, text);
  for (const m of s.matchAll(MARK)) {
    const name = m[1], node = name ? nodes[name] : undefined;
    if (name && node === undefined) continue; // an unknown placeholder stays as written
    out.push(s.slice(last, m.index) + (name ? '' : m[0][0]));
    last = m.index + m[0].length;
    if (name) out.push(typeof node === 'object' && node !== null ? createElement(Fragment, { key: i++ }, node) : node);
  }
  out.push(s.slice(last));
  return out.filter((x) => x !== '');
}

// One rule for every date and time the UI shows: the page's locale, Latin digits.
const when = (v: string | number | Date) => { const d = new Date(v); return isNaN(d.getTime()) ? null : d; };

export const fmt = {
  num,
  date(d: string | number | Date, opts: Intl.DateTimeFormatOptions): string {
    const x = when(d);
    return x ? dateFormat(opts).format(x) : '';
  },
  // ago.ts's cut-offs: with `hours`, under a day in hours and every older day as "N days ago"; without,
  // today, yesterday, "N days ago" under a week, then the local date (ISO, the same in every language).
  ago(ts: string, hours = false): string {
    const d = when(ts);
    if (!d) return '';
    const rtf = relativeFormat({ numeric: 'auto' });
    const hr = Math.floor((Date.now() - d.getTime()) / 36e5);
    if (hours && hr < 24) return rtf.format(-Math.max(hr, 0), 'hour');
    const n = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
    const day = new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10);
    return n < 7 || hours ? rtf.format(-Math.max(n, 0), 'day') : day;
  },
};

// Script of user text: over the first 400 chars, letters in Devanagari / Malayalam / Latin; a script with more than half the letters wins; under 3 letters or any other script: undefined (inherit the page).
export function langOf(text: string): string | undefined {
  const c = { hi: 0, ml: 0, en: 0 };
  let n = 0;
  for (const ch of text.slice(0, 400)) {
    if (!/\p{L}/u.test(ch)) continue;
    n++;
    const cp = ch.codePointAt(0)!;
    if (cp >= 0x900 && cp <= 0x97f) c.hi++;
    else if (cp >= 0xd00 && cp <= 0xd7f) c.ml++;
    else if (/\p{Script=Latin}/u.test(ch)) c.en++;
  }
  if (n < 3) return undefined;
  return (['hi', 'ml', 'en'] as const).find((k) => c[k] * 2 > n);
}
