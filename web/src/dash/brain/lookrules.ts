// The Brain look as pure data and rules (no DOM, no imports: the node tests import this file directly); look.ts holds the store.
// The owner's choices: the shape of a memory, the colour theme, which labels show, the websites, and (the Brain page's Look menu) the glow, the size of the
// points, how far the topics spread and whether the brain turns when idle. Kept in the key the old Look panel used ('keepfold.brain.style', a JSON object
// of the engine's style keys that differ from the default); store.ts keeps the render quality in the same object, so both writers leave the other's keys alone.
export type Shape = 'dot' | 'square';
type Tone = 'spectrum' | 'white';
export type Labels = 'atlas' | 'clusters' | 'none';
/** A three-step choice (glow, size, spread): less than usual, usual, more. */
export type Step = 'less' | 'normal' | 'more';
/** The ground of the Map and the List: the night stage, or a light warm vellum. The 3D views stay night (their light is additive, so they have no light ground). */
export type Ground = 'night' | 'vellum';
export type BrainLook = { shape: Shape; tone: Tone; labels: Labels; sites: boolean; ground: Ground; glow: Step; size: Step; spread: Step; spin: boolean };

export const SHAPES: Shape[] = ['dot', 'square'];
export const TONES: Tone[] = ['spectrum', 'white'];
export const LABEL_MODES: Labels[] = ['atlas', 'clusters', 'none'];
export const STEPS: Step[] = ['less', 'normal', 'more'];
export const GROUNDS: Ground[] = ['night', 'vellum'];
/** What an empty key means: squares, the topics' own muted hues (Spectrum, the Brain's look before these choices), every label, the websites shown.
 *  A stored 'ember' (a theme since removed) reads as the default. */
export const LOOK_DEFAULT: BrainLook = { shape: 'square', tone: 'spectrum', labels: 'atlas', sites: true, ground: 'night', glow: 'normal', size: 'normal', spread: 'normal', spin: true };
export const LOOK_KEY = 'keepfold.brain.style';

const pick = <T extends string>(v: unknown, list: T[], dflt: T): T => (list.includes(v as T) ? (v as T) : dflt);

/** The look a stored string holds: any bad or missing value is the default. */
export function parseLook(raw: string | null): BrainLook {
  let o: Record<string, unknown> = {};
  try { const p = JSON.parse(raw || 'null'); if (p && typeof p === 'object') o = p; } catch { /* bad JSON: the defaults */ }
  return {
    shape: pick(o.shape, SHAPES, LOOK_DEFAULT.shape),
    tone: pick(o.tone, TONES, LOOK_DEFAULT.tone),
    labels: pick(o.labels, LABEL_MODES, LOOK_DEFAULT.labels),
    sites: typeof o.sites === 'boolean' ? o.sites : LOOK_DEFAULT.sites,
    ground: pick(o.ground, GROUNDS, LOOK_DEFAULT.ground),
    glow: pick(o.glow, STEPS, LOOK_DEFAULT.glow),
    size: pick(o.size, STEPS, LOOK_DEFAULT.size),
    spread: pick(o.spread, STEPS, LOOK_DEFAULT.spread),
    spin: typeof o.spin === 'boolean' ? o.spin : LOOK_DEFAULT.spin,
  };
}

/** The string to store: the stored object with this look merged in (other keys, the quality, stay), a key at its default dropped; null when nothing is left. */
export function packLook(raw: string | null, look: BrainLook): string | null {
  let o: Record<string, unknown> = {};
  try { const p = JSON.parse(raw || 'null'); if (p && typeof p === 'object') o = p; } catch { /* start again */ }
  for (const k of Object.keys(LOOK_DEFAULT) as (keyof BrainLook)[]) { if (look[k] === LOOK_DEFAULT[k]) delete o[k]; else o[k] = look[k]; }
  return Object.keys(o).length ? JSON.stringify(o) : null;
}

// What each step means to the engine: the middle one is the engine's own Night values (nodeGlow 0.3, bloom 0.35, nodeScale 1, spread 1), so a look at its defaults changes nothing.
const GLOW = { less: { nodeGlow: 0.1, bloom: 0.15 }, normal: { nodeGlow: 0.3, bloom: 0.35 }, more: { nodeGlow: 0.8, bloom: 0.75 } };
const SIZE = { less: 0.8, normal: 1, more: 1.35 };
const SPREAD = { less: 0.9, normal: 1, more: 1.25 };

/** The engine's style keys for a look: every one (the ground is the page's, not the engine's), so the engine's own defaults (round dots, Spectrum) never decide. The turning is not a style key: host.ts sends it as the engine's spin. */
export const lookStyle = (l: BrainLook) => ({
  shape: l.shape, tone: l.tone, labels: l.labels, sites: l.sites, ...GLOW[l.glow], nodeScale: SIZE[l.size], spread: SPREAD[l.spread],
});

