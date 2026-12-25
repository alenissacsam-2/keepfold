// The Appearance choices as pure data and rules (no DOM, no CSS import: the node tests import this file directly). prefs.ts holds the store and the page side.
import { CITY_IDS } from './cities.ts';

export const ACCENTS =['ember', 'tide', 'moss', 'plum', 'graphite'] as const;
export const SIZES = ['90', '100', '115', '130'] as const;
export const DENSITIES = ['comfortable', 'compact'] as const;
export const CORNERS = ['round', 'soft', 'square'] as const;
export const GLASSES = ['glass', 'solid'] as const;
export const MOTIONS = ['full', 'reduced', 'off'] as const;
export const SKY_PINS = ['clock', 'dawn', 'day', 'dusk', 'night'] as const; // 'clock': the sky follows the sun
export const CITY_CHOICES: readonly string[] = ['', ...CITY_IDS]; // '': the time zone's main city
export type Prefs = {
  accent: (typeof ACCENTS)[number]; size: (typeof SIZES)[number]; density: (typeof DENSITIES)[number];
  corners: (typeof CORNERS)[number]; glass: (typeof GLASSES)[number]; motion: (typeof MOTIONS)[number];
  skyPin: (typeof SKY_PINS)[number]; city: string;
};
export const PREFS_DEFAULT: Prefs = { accent: 'ember', size: '100', density: 'comfortable', corners: 'round', glass: 'glass', motion: 'full', skyPin: 'clock', city: '' };
const LISTS: { [K in keyof Prefs]: readonly string[] } = { accent: ACCENTS, size: SIZES, density: DENSITIES, corners: CORNERS, glass: GLASSES, motion: MOTIONS, skyPin: SKY_PINS, city: CITY_CHOICES };
export const PREFS_KEY = 'keepfold-prefs';

/** The prefs a stored string holds: a bad or missing value is the default. */
export function parsePrefs(raw: string | null): Prefs {
  let o: Record<string, unknown> = {};
  try { const p = JSON.parse(raw || 'null'); if (p && typeof p === 'object') o = p; } catch { /* bad JSON: the defaults */ }
  const out = { ...PREFS_DEFAULT };
  for (const k of Object.keys(LISTS) as (keyof Prefs)[]) if (LISTS[k].includes(o[k] as string)) (out[k] as string) = o[k] as string;
  return out;
}
/** What to store: only the choices that differ from the default, or null when none does. */
export function packPrefs(p: Prefs): string | null {
  const o: Record<string, string> = {};
  for (const k of Object.keys(LISTS) as (keyof Prefs)[]) if (p[k] !== PREFS_DEFAULT[k]) o[k] = p[k];
  return Object.keys(o).length ? JSON.stringify(o) : null;
}


const TRUE = '(width >= 0px)', FALSE = '(width < 0px)'; // a media condition that always holds, and one that never does
const WORD = /\(prefers-reduced-(motion|transparency)(?::\s*(reduce|no-preference))?\)/g;
/** The media text of a rule written for the computer's preference, with that preference answered as `forced` says (a no-preference query then fails). */
export function overrideText(text: string, on: { motion: boolean; transparency: boolean }): string {
  return text.replace(WORD, (m, what: 'motion' | 'transparency', value?: string) => (on[what] ? (value === 'no-preference' ? FALSE : TRUE) : m));
}
