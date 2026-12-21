
// Keepfold's sounds, made in code (Web Audio): no audio files, nothing to fetch, so the static dashboard's
// default-src 'none' is no obstacle. Five short sounds, one DynamicsCompressor on the master bus, an
// AudioContext made only after the first user gesture, and three modes (Off, Subtle, Tactile). Silent while
// the page is hidden. reactions.ts plays them from data-sound attributes.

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
/** Master level per mode, before the compressor. */
export const LEVEL: Record<SoundMode, number> = { off: 0, subtle: 0.4, tactile: 0.8 };

/** The sound's length in ms: the end of its last voice. */
export const soundMs = (name: SoundName) => Math.round(Math.max(...SOUNDS[name].map((v) => v.at + v.dur)) * 1000);

const ATTACK = 0.003;
const FLOOR = 0.0001; // an exponential ramp cannot reach 0

type Io = { make: () => AudioContext; hidden: () => boolean; mode: () => SoundMode };

export function createEngine(io: Io) {
  let ctx: AudioContext | null = null;
  let master: GainNode;
  let noise: AudioBuffer;
  let gestured = false;

  // the first call after a user gesture builds the whole bus
  const ensure = () => {
    if (ctx) return ctx;
    ctx = io.make();
    master = ctx.createGain();
    const comp = ctx.createDynamicsCompressor();
    comp.threshold.value = -18;
    comp.knee.value = 12;
    comp.ratio.value = 4;
    comp.attack.value = 0.003;
    comp.release.value = 0.12;
    master.connect(comp);
    comp.connect(ctx.destination);
    noise = ctx.createBuffer(1, Math.ceil(ctx.sampleRate * 0.2), ctx.sampleRate);
    const d = noise.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    return ctx;
  };

  const voice = (c: AudioContext, v: Voice, t0: number) => {
    const start = t0 + v.at, end = start + v.dur;
    const amp = c.createGain();
    let src: OscillatorNode | AudioBufferSourceNode;
    if (v.kind === 'tone') {
      const o = c.createOscillator();
      o.type = v.wave ?? 'sine';
      o.frequency.setValueAtTime(v.from, start);
      if (v.to !== v.from) o.frequency.exponentialRampToValueAtTime(v.to, end);
      o.connect(amp);
      src = o;
    } else {
      const n = c.createBufferSource();
      n.buffer = noise;
      const band = c.createBiquadFilter();
      band.type = 'bandpass';
      band.Q.value = 1.2;
      band.frequency.setValueAtTime(v.from, start);
      if (v.to !== v.from) band.frequency.exponentialRampToValueAtTime(v.to, end);
      n.connect(band);
      band.connect(amp);
      src = n;
    }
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
      if (!this.audible()) return false;
      const mode = io.mode();
      const c = ensure();
      if (c.state === 'suspended') void c.resume();
      master.gain.setValueAtTime(LEVEL[mode], c.currentTime);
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

// ---- the app's engine ----

const engine = createEngine({ make: () => new AudioContext(), hidden: () => document.hidden, mode: getSoundMode });
/**
 * Play a sound once the press has painted. The first call builds an AudioContext (about 100 ms on a computer with no audio device,
 * and audio work after it can hold the next frame), so doing it inside the click handler made the first chip press miss the
 * 200 ms interaction budget. Same answer as the engine's: false when it stays silent.
 */
export function play(name: SoundName): boolean {
  if (!engine.audible()) return false;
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
