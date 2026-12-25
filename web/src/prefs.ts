import './prefs.css';
import { createStore, useStore } from './store';

// The look of the app itself, the settings that only change how Keepfold looks and moves on this computer (Appearance): the accent, the text size,
// the density, the corners, glass or solid, and motion. One store, one localStorage key, one write path. Each choice is a data attribute on <html>,
// set only when it is not the default, so a default page carries nothing; prefs.css gives the attributes their values. applyTheme (theme.ts) calls
// applyPrefs before the first paint, in the app and in the dashboard, and a `storage` event keeps a second open page in step.
//
// Motion and glass are the two that a user's own computer already decides (prefers-reduced-motion, prefers-reduced-transparency). Here a choice
// overrides them, and the code has two ways in: every stylesheet rule written for that query is switched on through the CSSOM (the media text of the rule
// is replaced), and matchMedia answers the same query for the scripts (the motion library, the mascot, the Brain engine). Full and Glass leave the
// computer's own setting alone.
export * from './prefsrules';
import { setSkyChoice } from './solar';
import { PREFS_DEFAULT, PREFS_KEY, packPrefs, parsePrefs, overrideText, type Prefs } from './prefsrules';

const read = () => { try { return localStorage.getItem(PREFS_KEY); } catch { return null; } /* storage blocked */ };
export const prefs = createStore<Prefs>(parsePrefs(read()));
export const usePrefs = () => useStore(prefs);

// ---- the computer's two preferences, overridden on request ----

const html = document.documentElement;
const forced = { motion: false, transparency: false };
const original = new WeakMap<CSSMediaRule, string>();

function walk(rules: CSSRuleList, depth = 0) {
  for (const r of Array.from(rules)) {
    if (r instanceof CSSMediaRule) {
      const was = original.get(r) ?? r.media.mediaText;
      if (/prefers-reduced-(motion|transparency)/.test(was)) {
        original.set(r, was);
        try { r.media.mediaText = overrideText(was, forced); } catch { /* a condition this browser will not take: the rule keeps its own */ }
      }
    }
    const inner = (r as CSSGroupingRule).cssRules;
    if (inner && depth < 6) walk(inner, depth + 1);
  }
}
function restyleSheets() {
  for (const s of Array.from(document.styleSheets)) {
    try { walk(s.cssRules); } catch { /* a sheet from another origin: nothing of ours */ }
  }
}
let watching = false;
function watchSheets() {
  if (watching) return;
  watching = true;
  // a stylesheet that loads later (a screen's chunk) gets the same answer
  new MutationObserver((list) => {
    for (const m of list) for (const n of Array.from(m.addedNodes)) {
      if (n instanceof HTMLLinkElement && n.rel === 'stylesheet') n.addEventListener('load', restyleSheets, { once: true });
      else if (n instanceof HTMLStyleElement) queueMicrotask(restyleSheets);
    }
  }).observe(document.head, { childList: true });
  addEventListener('DOMContentLoaded', restyleSheets);
  addEventListener('load', restyleSheets);
  for (const l of Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel=stylesheet]'))) l.addEventListener('load', restyleSheets, { once: true });
}

// matchMedia answers the motion query from the choice, and tells whoever listens when the choice changes
const realMatch = window.matchMedia.bind(window);
const SIMPLE = /^\(\s*prefers-reduced-motion\s*(?::\s*(reduce|no-preference)\s*)?\)$/;
const fakes = new Set<WeakRef<MotionQuery>>();
class MotionQuery extends EventTarget {
  media: string;
  onchange: ((e: Event) => void) | null = null;
  private real: MediaQueryList;
  private noPref: boolean;
  constructor(media: string, noPref: boolean) {
    super();
    this.media = media;
    this.noPref = noPref;
    this.real = realMatch(media);
    this.real.addEventListener('change', () => this.tell());
  }
  get matches() { return forced.motion ? !this.noPref : this.real.matches; }
  tell() {
    const e = Object.assign(new Event('change'), { matches: this.matches, media: this.media });
    this.onchange?.(e);
    this.dispatchEvent(e);
  }
  addListener(f: (e: Event) => void) { this.addEventListener('change', f); }
  removeListener(f: (e: Event) => void) { this.removeEventListener('change', f); }
}
window.matchMedia = (q: string): MediaQueryList => {
  const m = SIMPLE.exec(q);
  if (!m) return realMatch(q);
  const f = new MotionQuery(q, m[1] === 'no-preference');
  fakes.add(new WeakRef(f));
  return f as unknown as MediaQueryList;
};

// Off: the page's own animations and transitions run for 1 ms (prefs.css does the CSS ones), and the script ones the same
const animate = Element.prototype.animate;
Element.prototype.animate = function (this: Element, keyframes, options) {
  if (html.dataset.motion === 'off') options = typeof options === 'number' ? 1 : { ...options, duration: 1, delay: 0, endDelay: 0 };
  return animate.call(this, keyframes, options);
};

let lastMotion = false;
function setAttr(name: string, value: string, dflt: string) {
  if (value === dflt) delete html.dataset[name]; else html.dataset[name] = value;
}
/** Put the stored choices on <html>. Called before the first paint and after every change. */
export function applyPrefs() {
  const p = prefs.get();
  for (const k of Object.keys(PREFS_DEFAULT) as (keyof Prefs)[]) {
    if (k !== 'skyPin' && k !== 'city') setAttr(k === 'size' ? 'text' : k, p[k], PREFS_DEFAULT[k]); // the sky has its own html[data-sky] (solar.ts)
  }
  setSkyChoice(p.skyPin, p.city);
  forced.motion = p.motion !== 'full';
  forced.transparency = p.glass === 'solid';
  if (forced.motion || forced.transparency || lastMotion) { watchSheets(); restyleSheets(); }
  if (forced.motion !== lastMotion) { lastMotion = forced.motion; for (const w of fakes) { const f = w.deref(); if (f) f.tell(); else fakes.delete(w); } }
}

export function setPrefs(part: Partial<Prefs>) {
  const next = { ...prefs.get(), ...part };
  try {
    const s = packPrefs(next);
    if (s) localStorage.setItem(PREFS_KEY, s); else localStorage.removeItem(PREFS_KEY);
  } catch { /* not kept: it lasts until the page closes */ }
  prefs.set(next);
  applyPrefs();
}

addEventListener('storage', (e) => {
  if (e.key !== PREFS_KEY && e.key !== null) return;
  prefs.set(parsePrefs(read()));
  applyPrefs();
});
