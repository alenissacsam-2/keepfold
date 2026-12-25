// The Brain look as pure data and rules (no DOM, no imports: the node tests import this file directly); look.ts holds the store.
// The owner's four choices: the shape of a memory, the colour theme, which labels show, and the websites. Kept in the key the old Look panel used
// ('keepfold.brain.style', a JSON object of the engine's style keys that differ from the default); store.ts keeps the render quality in the same
// object, so both writers leave the other's keys alone.
export type Shape = 'dot' | 'square';
type Tone = 'spectrum' | 'white';
export type Labels = 'atlas' | 'clusters' | 'none';
/** The ground of the Map and the List: the night stage, or a light warm vellum. The 3D views stay night (their light is additive, so they have no light ground). */
export type Ground = 'night' | 'vellum';
export type BrainLook = { shape: Shape; tone: Tone; labels: Labels; sites: boolean; ground: Ground };

export const SHAPES: Shape[] = ['dot', 'square'];
export const TONES: Tone[] = ['spectrum', 'white'];
export const LABEL_MODES: Labels[] = ['atlas', 'clusters', 'none'];
export const GROUNDS: Ground[] = ['night', 'vellum'];
/** What an empty key means: squares, the topics' own muted hues (Spectrum, the Brain's look before these choices), every label, the websites shown.
 *  A stored 'ember' (a theme since removed) reads as the default. */
export const LOOK_DEFAULT: BrainLook = { shape: 'square', tone: 'spectrum', labels: 'atlas', sites: true, ground: 'night' };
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
  };
}

/** The string to store: the stored object with this look merged in (other keys, the quality, stay), a key at its default dropped; null when nothing is left. */
export function packLook(raw: string | null, look: BrainLook): string | null {
  let o: Record<string, unknown> = {};
  try { const p = JSON.parse(raw || 'null'); if (p && typeof p === 'object') o = p; } catch { /* start again */ }
  for (const k of Object.keys(LOOK_DEFAULT) as (keyof BrainLook)[]) { if (look[k] === LOOK_DEFAULT[k]) delete o[k]; else o[k] = look[k]; }
  return Object.keys(o).length ? JSON.stringify(o) : null;
}

/** The engine's style keys for a look: all four (the ground is the page's, not the engine's), so the engine's own defaults (round dots, Spectrum) never decide. */
export const lookStyle = (l: BrainLook) => ({ shape: l.shape, tone: l.tone, labels: l.labels, sites: l.sites });

