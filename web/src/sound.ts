
// Keepfold's sounds, made in code (Web Audio): no audio files, nothing to fetch, so the static dashboard's
// default-src 'none' is no obstacle. Five short sounds, one DynamicsCompressor on the master bus, an
// AudioContext made only after the first user gesture, three modes (Off, Subtle, Tactile), a volume and a
// choice of which of the five play. Silent while the page is hidden. reactions.ts plays them from data-sound attributes.

export type SoundName = 'tap' | 'keep' | 'skip' | 'voice' | 'error';
export type SoundMode = 'off' | 'subtle' | 'tactile';
export const SOUND_MODES: SoundMode[] = ['off', 'subtle', 'tactile'];

/** One voice of a sound: a tone or a band of noise sweeping `from` to `to` Hz, starting `at` seconds in, lasting `dur`. */
export type Voice = { kind: 'tone' | 'noise'; wave?: OscillatorType; from: number; to: number; at: number; dur: number; peak: number };

// Lengths follow the sound's job: a tap is felt more than heard (25 ms), the keep dyad is the one sound with a
// tail (160 ms), a skip is a soft brush (75 ms), the voice sweep rises (105 ms), an error steps down (130 ms).
export const SOUNDS: Record<SoundName, Voice[]> = {
  tap: [{ kind: 'tone', wave: 'triangle', from: 1800, to: 1200, at: 0, dur: 0.025, peak: 0.5 }],
  keep: [
    { kind: 'tone', wave: 'sine', from: 784, to: 784, at: 0, dur: 0.12, peak: 0.45 },
    { kind: 'tone', wave: 'sine', from: 1175, to: 1175, at: 0.04, dur: 0.12, peak: 0.35 },
  ],
  skip: [{ kind: 'noise', from: 2600, to: 1400, at: 0, dur: 0.075, peak: 0.4 }],
  voice: [{ kind: 'tone', wave: 'sine', from: 420, to: 960, at: 0, dur: 0.105, peak: 0.4 }],
  error: [{ kind: 'tone', wave: 'triangle', from: 233, to: 165, at: 0, dur: 0.13, peak: 0.55 }],
};
/** Tactile adds a 4 ms click at the front of the pressing sounds, so a press has an edge. */
export const CLICK: Voice = { kind: 'noise', from: 4200, to: 4200, at: 0, dur: 0.004, peak: 0.5 };
const CLICKED = new Set<SoundName>(['tap', 'keep', 'skip']);
/** The five, in the order Appearance lists them: the ones a person chooses between. */
export const SOUND_NAMES: SoundName[] = ['keep', 'skip', 'tap', 'voice', 'error'];
/** The volume steps Appearance offers, as a share of the mode's level. */
export const VOLUMES = [0.25, 0.5, 0.75, 1] as const;
/** Master level per mode, before the compressor. */
export const LEVEL: Record<SoundMode, number> = { off: 0, subtle: 0.4, tactile: 0.8 };

/** The sound's length in ms: the end of its last voice. */
export const soundMs = (name: SoundName) => Math.round(Math.max(...SOUNDS[name].map((v) => v.at + v.dur)) * 1000);

const ATTACK = 0.003;
const FLOOR = 0.0001; // an exponential ramp cannot reach 0

type Io = { make: () => AudioContext; hidden: () => boolean; mode: () => SoundMode; volume?: () => number; plays?: (name: SoundName) => boolean };

/** The shared output: a master gain into a compressor, and a short buffer of noise for the hiss voices. */
function buildBus(ctx: AudioContext) {
  const master = ctx.createGain();
  const comp = ctx.createDynamicsCompressor();
  comp.threshold.value = -18;
  comp.knee.value = 12;
  comp.ratio.value = 4;
  comp.attack.value = 0.003;
  comp.release.value = 0.12;
  master.connect(comp);
  comp.connect(ctx.destination);
  const noise = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * 0.2), ctx.sampleRate);
  const d = noise.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
  return { master, noise };
}

/** A voice's source (an oscillator, or noise through a band filter) wired into `amp`, its pitch gliding from `v.from` to `v.to`. */
function connectSource(c: AudioContext, v: Voice, amp: GainNode, noise: AudioBuffer, start: number, end: number) {
  if (v.kind === 'tone') {
    const o = c.createOscillator();
    o.type = v.wave ?? 'sine';
    o.frequency.setValueAtTime(v.from, start);
    if (v.to !== v.from) o.frequency.exponentialRampToValueAtTime(v.to, end);
    o.connect(amp);
    return o;
  }
  const n = c.createBufferSource();
  n.buffer = noise;
  const band = c.createBiquadFilter();
  band.type = 'bandpass';
  band.Q.value = 1.2;
  band.frequency.setValueAtTime(v.from, start);
  if (v.to !== v.from) band.frequency.exponentialRampToValueAtTime(v.to, end);
  n.connect(band);
  band.connect(amp);
  return n;
}

export function createEngine(io: Io) {
  let ctx: AudioContext | null = null;
  let master: GainNode;
  let noise: AudioBuffer;
  let gestured = false;

  // the first call after a user gesture builds the whole bus
  const ensure = () => {
    if (ctx) return ctx;
    ctx = io.make();
    ({ master, noise } = buildBus(ctx));
    return ctx;
  };

  const voice = (c: AudioContext, v: Voice, t0: number) => {
    const start = t0 + v.at, end = start + v.dur;
    const amp = c.createGain();
    const src = connectSource(c, v, amp, noise, start, end);
    amp.gain.setValueAtTime(FLOOR, start);
    amp.gain.exponentialRampToValueAtTime(v.peak, start + Math.min(ATTACK, v.dur / 2));
    amp.gain.exponentialRampToValueAtTime(FLOOR, end);
    amp.connect(master);
    src.start(start);
    src.stop(end + 0.01);
    src.onended = () => amp.disconnect();
  };

  return {
    /** A user gesture happened: from now on a sound may be made. */
    unlock() {
      gestured = true;
    },
    get context() {
      return ctx;
    },
    /** Whether a sound would play now: not Off, a gesture happened, the page is visible. */
    audible: () => io.mode() !== 'off' && gestured && !io.hidden(),
    /** Play a sound; false when it stayed silent (Off, a hidden page, or no gesture yet). */
    play(name: SoundName): boolean {
      if (!this.audible() || (io.plays && !io.plays(name))) return false;
      const mode = io.mode();
      const c = ensure();
      if (c.state === 'suspended') void c.resume();
      master.gain.setValueAtTime(LEVEL[mode] * (io.volume?.() ?? 1), c.currentTime);
      const t0 = c.currentTime + 0.005;
      for (const v of SOUNDS[name]) voice(c, v, t0);
      if (mode === 'tactile' && CLICKED.has(name)) voice(c, CLICK, t0);
      return true;
    },
  };
}

// ---- the mode: one UI preference, kept in localStorage like the theme and the rail ----

const KEY = 'keepfold-sound';
let mode: SoundMode | null = null;
const subs = new Set<() => void>();

function stored(): SoundMode {
  try {
    const v = localStorage.getItem(KEY);
    return SOUND_MODES.includes(v as SoundMode) ? (v as SoundMode) : 'subtle';
  } catch {
    return 'subtle'; /* storage off */
  }
}
export const getSoundMode = (): SoundMode => (mode ??= stored());
export function setSoundMode(next: SoundMode) {
  mode = next;
  try {
    localStorage.setItem(KEY, next);
  } catch {
    /* storage off: the choice lasts until the page closes */
  }
  subs.forEach((f) => f());
}
/** Call f whenever the sound mode changes (a React screen reads it with useSyncExternalStore; this module stays free of React, so node tests import it bare). */
export const watchSoundMode = (f: () => void) => {
  subs.add(f);
  return () => {
    subs.delete(f);
  };
};

// ---- the volume and the sounds that play: kept beside the mode, as one JSON object that holds only what differs from the default (full volume, all five) ----

const OPTS_KEY = 'keepfold-sound-opts';
type Opts = { volume: number; off: SoundName[] };
let opts: Opts | null = null;
/** The options a stored string holds: a bad volume is full, an unknown sound name is dropped. */
export function parseOpts(raw: string | null): Opts {
  let o: { volume?: unknown; off?: unknown } = {};
  try { const p = JSON.parse(raw || 'null'); if (p && typeof p === 'object') o = p; } catch { /* bad JSON: the defaults */ }
  const volume = (VOLUMES as readonly number[]).includes(o.volume as number) ? (o.volume as number) : 1;
  return { volume, off: Array.isArray(o.off) ? SOUND_NAMES.filter((n) => (o.off as unknown[]).includes(n)) : [] };
}
const optsNow = (): Opts => (opts ??= (() => { try { return parseOpts(localStorage.getItem(OPTS_KEY)); } catch { return parseOpts(null); } })());
function keepOpts(next: Opts) {
  opts = next;
  try {
    if (next.volume === 1 && !next.off.length) localStorage.removeItem(OPTS_KEY);
    else localStorage.setItem(OPTS_KEY, JSON.stringify({ ...(next.volume === 1 ? {} : { volume: next.volume }), ...(next.off.length ? { off: next.off } : {}) }));
  } catch { /* storage off: the choice lasts until the page closes */ }
  subs.forEach((f) => f());
}
export const getSoundVolume = (): number => optsNow().volume;
export const setSoundVolume = (volume: number) => keepOpts({ ...optsNow(), volume });
/** Whether this sound is one of the ones that play (the mode and the volume are separate). */
export const soundPlays = (name: SoundName): boolean => !optsNow().off.includes(name);
export const setSoundPlays = (name: SoundName, on: boolean) => keepOpts({ ...optsNow(), off: SOUND_NAMES.filter((n) => (n === name ? !on : !soundPlays(n))) });

// ---- the app's engine ----

const engine = createEngine({ make: () => new AudioContext(), hidden: () => document.hidden, mode: getSoundMode, volume: getSoundVolume, plays: soundPlays });
/**
 * Play a sound once the press has painted. The first call builds an AudioContext (about 100 ms on a computer with no audio device,
 * and audio work after it can hold the next frame), so doing it inside the click handler made the first chip press miss the
 * 200 ms interaction budget. Same answer as the engine's: false when it stays silent.
 */
export function play(name: SoundName): boolean {
  if (!engine.audible() || !soundPlays(name)) return false;
  requestAnimationFrame(() => setTimeout(() => engine.play(name), 0)); // after the frame that shows the press, not before it
  return true;
}

/** Listen for the first gesture (once); sounds stay silent before it. Call once. */
export function armSound() {
  const open = (e: Event) => {
    if (!e.isTrusted) return; // a script's own event is no gesture
    engine.unlock();
    for (const e of ['pointerdown', 'keydown']) document.removeEventListener(e, open, true);
  };
  for (const e of ['pointerdown', 'keydown']) document.addEventListener(e, open, { capture: true, passive: true });
}
