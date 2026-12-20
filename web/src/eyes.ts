import type { MascotState } from './Mascot';
import { app } from './state';
import { createStore, useStore } from './store';

// The rail eyes react to real events only: wake (the page shows again), saving, recall, sleep
// (the app is gone). Everything else is the idle blink.
const st = createStore({ flash: null as MascotState | null, recall: false });
let timer = 0;

export function flash(state: 'wake' | 'saving', ms: number) {
  clearTimeout(timer);
  st.set({ flash: state });
  timer = window.setTimeout(() => st.set({ flash: null }), ms);
}
/** A search or chat recall runs (true) or ended (false). */
export const setRecall = (on: boolean) => st.set({ recall: on });

export function useEyes(): MascotState {
  const s = useStore(st);
  const gone = useStore(app).gone;
  return gone ? 'sleep' : (s.flash ?? (s.recall ? 'recall' : 'idle'));
}

// ---- the moods the page gives every mascot at once (reactions.ts): the box leans in as a keep is pressed,
// folds when it lands, and listens while someone types or speaks. Only a mascot that is awake (on screen, the
// page shown, no reduced motion) counts, and with none awake nothing is set and no timer runs. ----
export type Mood = 'anticipate' | 'fold' | 'listen';
const mood = createStore({ now: null as Mood | null });
let moodTimer = 0;
let awake = 0;

/** A mascot woke (+1) or went to sleep (-1); the last one asleep clears the mood. */
export function mascotAwake(by: 1 | -1) {
  awake = Math.max(0, awake + by);
  if (awake) return;
  clearTimeout(moodTimer);
  mood.set({ now: null });
}
/** Show a mood; with `ms` it ends by itself. Does nothing when no mascot is awake. */
export function setMood(now: Mood, ms = 0) {
  if (!awake) return;
  clearTimeout(moodTimer);
  mood.set({ now });
  if (ms) moodTimer = window.setTimeout(() => mood.set({ now: null }), ms);
}
/** End a mood, but only if it is still that one (a fold is not cut short by a listen ending). */
export function endMood(m: Mood) {
  if (mood.get().now !== m) return;
  clearTimeout(moodTimer);
  mood.set({ now: null });
}
/** Voice (or anything else that listens) starts or stops. */
export const setListening = (on: boolean) => (on ? setMood('listen') : endMood('listen'));
export const useMood = () => useStore(mood).now;

// ---- the opt-in fidget: off unless the learner turns it on (a UI preference, in localStorage like the theme) ----
const FIDGET = 'keepfold-fidget';
const fidget = createStore({
  on: (() => {
    try {
      return localStorage.getItem(FIDGET) === 'on';
    } catch {
      return false; /* storage off */
    }
  })(),
});
export function setFidget(on: boolean) {
  fidget.set({ on });
  try {
    localStorage.setItem(FIDGET, on ? 'on' : 'off');
  } catch {
    /* storage off */
  }
}
export const useFidget = () => useStore(fidget).on;
