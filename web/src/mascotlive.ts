import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { onKept, typing, useHungry, useMood } from './eyes';
import {
  FIDGET_MS, FLUSTER_MS, GLANCE_AFTER_MS, GLANCE_MS, NO_TAPS,
  crack, gaze, glanceTarget, pick, tap, tilt, typedGaze, wait, type TapKind,
} from './mascotmath';
import { play as playSound } from './sound';

// The mascot's behaviour, as hooks, with no art in them: mascot.css animates what these switch on, through
// data attributes and a few custom properties on the <svg>. Every timer made here is cleared on unmount, and
// nothing runs (no timer, no listener, no frame) while the mascot is not `live`.

const REDUCE = '(prefers-reduced-motion: reduce)';
export function useReducedMotion() {
  const [r, setR] = useState(() => matchMedia(REDUCE).matches);
  useEffect(() => {
    const m = matchMedia(REDUCE);
    const f = () => setR(m.matches);
    f();
    m.addEventListener('change', f);
    return () => m.removeEventListener('change', f);
  }, []);
  return r;
}

/** True while the mascot can be seen and the window is in use: on screen, page shown, window focused. */
export function useAwake(ref: RefObject<SVGSVGElement | null>) {
  const [seen, setSeen] = useState(true); // true until the observer says otherwise: the first frame is not a pause
  const [shown, setShown] = useState(() => !document.hidden);
  const [focused, setFocused] = useState(true);
  useEffect(() => {
    const el = ref.current;
    const io = el && typeof IntersectionObserver === 'function' ? new IntersectionObserver((es) => setSeen(es[es.length - 1].isIntersecting)) : null;
    if (el) io?.observe(el);
    const vis = () => setShown(!document.hidden);
    const on = () => setFocused(true), off = () => setFocused(false);
    document.addEventListener('visibilitychange', vis);
    addEventListener('focus', on);
    addEventListener('blur', off);
    return () => {
      io?.disconnect();
      document.removeEventListener('visibilitychange', vis);
      removeEventListener('focus', on);
      removeEventListener('blur', off);
    };
  }, [ref]);
  return seen && shown && focused;
}

/** The sky is in its night phase (solar.ts sets html[data-sky]). */
export function useNight() {
  const html = document.documentElement;
  const [night, setNight] = useState(() => html.dataset.sky === 'night');
  useEffect(() => {
    const f = () => setNight(html.dataset.sky === 'night');
    f();
    const mo = new MutationObserver(f);
    mo.observe(html, { attributes: true, attributeFilter: ['data-sky'] });
    return () => mo.disconnect();
  }, [html]);
  return night;
}

/** `later(fn, ms)` is setTimeout that is cleared when the component unmounts; `cancel(id)` ends one early. */
export function useLater() {
  const ids = useRef(new Set<number>());
  useEffect(() => {
    const all = ids.current;
    return () => all.forEach(clearTimeout);
  }, []);
  const later = useCallback((fn: () => void, ms: number) => {
    const id = window.setTimeout(() => {
      ids.current.delete(id);
      fn();
    }, ms);
    ids.current.add(id);
    return id;
  }, []);
  const cancel = useCallback((id: number) => {
    clearTimeout(id);
    ids.current.delete(id);
  }, []);
  return { later, cancel };
}

/** Run `fire` after a random wait in `range`, then again, until `on` goes false or the component unmounts. */
export function useRandomTimer(on: boolean, range: [number, number], fire: () => void) {
  const [lo, hi] = range;
  const act = useRef(fire);
  act.current = fire;
  useEffect(() => {
    if (!on) return undefined;
    let t = 0;
    const next = () => {
      t = window.setTimeout(() => {
        act.current();
        next();
      }, wait([lo, hi]));
    };
    next();
    return () => clearTimeout(t);
  }, [on, lo, hi]);
}

const set = (el: Element, name: string, value: number) => (el as SVGElement).style.setProperty(name, value.toFixed(2));
const clear = (el: Element, ...names: string[]) => names.forEach((n) => (el as SVGElement).style.removeProperty(n));
const finePointer = () => matchMedia('(pointer: fine)').matches;

/**
 * Where the mascot looks, and how it leans. ONE requestAnimationFrame at a time, for whichever of three things is
 * in charge: the pointer (eyes, a turn of the box, the lid's curious crack), a drag (it looks at the drag), or typing
 * in the Ask bar (the eyes go left to right as the text grows, the box leans toward the field). With the pointer
 * still for a while, or no fine pointer at all, it glances about by itself. It writes --gx --gy --tilt --curious.
 */
export function useLook(ref: RefObject<SVGSVGElement | null>, on: boolean, glances: boolean, full: boolean) {
  const mood = useMood();
  const hungry = useHungry();
  const mode = hungry ? 'drag' : mood === 'listen' ? 'type' : 'point';
  useEffect(() => {
    const el = ref.current;
    if (!el || !on) return undefined;
    let frame = 0, px = 0, py = 0, moved = -Infinity;
    const centre = () => {
      const r = el.getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2];
    };
    const lean = (target: [number, number], eyes?: [number, number]) => {
      const [cx, cy] = centre();
      const [dx, dy] = [target[0] - cx, target[1] - cy];
      const [x, y] = eyes ?? gaze(dx, dy);
      set(el, '--gx', x);
      set(el, '--gy', y);
      if (!full) return;
      set(el, '--tilt', tilt(dx));
      set(el, '--curious', mode === 'point' ? crack(Math.hypot(dx, dy)) : 0);
    };
    const frameOf = () => {
      frame = 0;
      lean([px, py]);
    };
    const aim = (e: PointerEvent | DragEvent) => {
      px = e.clientX;
      py = e.clientY;
      moved = performance.now();
      if (!frame) frame = requestAnimationFrame(frameOf);
    };
    const offs: Array<() => void> = [];
    if (mode === 'type') {
      const typed = () => {
        const { len, at } = typing.get();
        if (at) lean(at, typedGaze(len));
      };
      typed();
      offs.push(typing.sub(typed));
    } else {
      const event = mode === 'drag' ? 'dragover' : 'pointermove';
      document.addEventListener(event, aim as EventListener, { passive: true, capture: mode === 'drag' });
      offs.push(() => document.removeEventListener(event, aim as EventListener, { capture: mode === 'drag' }));
    }
    let glance = 0;
    const glanceLater = () => {
      glance = window.setTimeout(() => {
        const rested = performance.now() - moved >= GLANCE_AFTER_MS;
        if (mode === 'point' && (rested || !finePointer())) {
          const [x, y] = glanceTarget();
          set(el, '--gx', x);
          set(el, '--gy', y);
          set(el, '--tilt', 0);
        }
        glanceLater();
      }, wait(GLANCE_MS));
    };
    if (glances && mode === 'point') glanceLater();
    return () => {
      offs.forEach((off) => off());
      clearTimeout(glance);
      cancelAnimationFrame(frame);
      clear(el, '--gx', '--gy', '--tilt', '--curious');
    };
  }, [ref, on, glances, full, mode]);
}

// ---- the reactions: a tap, a streak of taps, a night tap, a chomp, a yawn ----

export type Reaction = 'hop' | 'flustered' | 'stretch' | 'chomp' | 'glad';
/** How long each reaction keeps its attribute (and so its expression), ms. */
const REACTION_MS: Record<Reaction, number> = { hop: 1000, flustered: FLUSTER_MS, stretch: 1600, chomp: 1100, glad: 900 };
export const YAWN_MS = 1800;

/**
 * The mascot's answer to touch. Attributes are written on the <svg> directly (data-press while held, data-react for
 * a reaction) so a new tap restarts the running reaction at once and nothing ever queues. `reacts` says whether the
 * mascot is in a state that reacts at all; `calm` and `night` pick the night stretch.
 */
export function useReactions(ref: RefObject<SVGSVGElement | null>, o: { reacts: boolean; full: boolean; night: boolean; live: boolean }) {
  const { later, cancel } = useLater();
  const taps = useRef(NO_TAPS);
  const timer = useRef(0);
  const down = useRef(false); // a press that began on this mascot: a release elsewhere is no tap
  const opts = useRef(o);
  opts.current = o;

  const play = useCallback((name: Reaction) => {
    const el = ref.current;
    if (!el) return;
    cancel(timer.current);
    el.removeAttribute('data-react');
    void el.getBoundingClientRect(); // a style flush, so setting it again restarts the animation
    el.setAttribute('data-react', name);
    timer.current = later(() => el.removeAttribute('data-react'), REACTION_MS[name]);
  }, [ref, later, cancel]);

  const press = useCallback(() => {
    down.current = true;
    if (opts.current.reacts) ref.current?.setAttribute('data-press', 'true');
  }, [ref]);
  const unpress = useCallback(() => {
    down.current = false;
    ref.current?.removeAttribute('data-press');
  }, [ref]);

  /** A tap lands (a release of the pointer, or Enter or Space on the pettable button). */
  const touch = useCallback(() => {
    const { reacts, full, night } = opts.current;
    if (!reacts) return;
    if (!full) return play('glad');
    if (night) {
      play('stretch');
      return void playSound('tap');
    }
    const [next, kind]: [typeof taps.current, TapKind] = tap(taps.current, performance.now());
    taps.current = next;
    if (kind === 'none') return;
    play(kind);
    playSound('tap');
  }, [play]);

  // a real "kept" (or a drop an existing zone took): the full mascot chomps
  useEffect(() => {
    if (!o.live || !o.full || !o.reacts) return undefined;
    return onKept(() => play('chomp'));
  }, [o.live, o.full, o.reacts, play]);

  /** The pointer is released over the mascot: a tap only if the press began here. */
  const release = useCallback(() => {
    const tapped = down.current;
    unpress();
    if (tapped) touch();
  }, [unpress, touch]);

  return { play, press, unpress, release, touch };
}

// ---- the quiet micro-behaviours ----

export type Micro = 'shift' | 'glance' | 'peek';
export const MICROS: readonly Micro[] = ['shift', 'glance', 'peek'];
const MICRO_MS: Record<Micro, number> = { shift: 1500, glance: 1700, peek: 1300 };

/** Now and then, never twice in a row, one small thing; null between. */
export function useMicro(on: boolean) {
  const { later } = useLater();
  const [micro, setMicro] = useState<Micro | null>(null);
  const prev = useRef<Micro | null>(null);
  useEffect(() => setMicro(null), [on]);
  useRandomTimer(on, FIDGET_MS, () => {
    const next = pick(MICROS, prev.current);
    prev.current = next;
    setMicro(next);
    later(() => setMicro(null), MICRO_MS[next]);
  });
  return micro;
}

/** The yawn on the way into night: true for a moment after the sky turns, before the mascot settles into its rest. */
export function useYawn(night: boolean, can: boolean) {
  const { later } = useLater();
  const [yawn, setYawn] = useState(false);
  const was = useRef(night);
  useEffect(() => {
    const turned = night && !was.current;
    was.current = night;
    if (!turned || !can) return;
    setYawn(true);
    later(() => setYawn(false), YAWN_MS);
  }, [night, can, later]);
  return yawn;
}

/** The calm blink: single, or one time in four a double; `blink` is true while the lids are down. */
export function useBlink(on: boolean, range: [number, number], isDouble: () => boolean) {
  const { later } = useLater();
  const [blink, setBlink] = useState<'one' | 'two' | null>(null);
  useEffect(() => setBlink(null), [on]);
  useRandomTimer(on, range, () => {
    const two = isDouble();
    setBlink(two ? 'two' : 'one');
    later(() => setBlink(null), two ? 380 : 220);
  });
  return blink;
}

/** While it listens, a space or a pause in the typing twitches the lid once (data-twitch, restarted each time). */
export function useTwitch(ref: RefObject<SVGSVGElement | null>, on: boolean) {
  const { later } = useLater();
  useEffect(() => {
    const el = ref.current;
    if (!el || !on) return undefined;
    let seen = typing.get().twitch;
    return typing.sub(() => {
      const { twitch } = typing.get();
      if (twitch === seen) return;
      seen = twitch;
      el.removeAttribute('data-twitch');
      void el.getBoundingClientRect(); // a style flush, so the animation starts again
      el.setAttribute('data-twitch', '');
      later(() => el.removeAttribute('data-twitch'), 240);
    });
  }, [ref, on, later]);
}
