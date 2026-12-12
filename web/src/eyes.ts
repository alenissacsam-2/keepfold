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
