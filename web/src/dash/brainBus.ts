import { createStore } from '../store';

// Home's rows talk to the brain through these. D2 builds the brain and wires them (it listens for the
// two events, or replaces the methods); until then nothing listens, so a call does nothing. The events
// are how a test sees that a row called.
const tell = (name: string, id: string | null) => document.dispatchEvent(new CustomEvent(name, { detail: id }));
export const brainBus = {
  /** A row was pointed at or focused (null: left). */
  hover(id: string | null): void { tell('kf:brain-hover', id); },
  /** "Show in brain": the page to fly to. */
  show(id: string): void { tell('kf:brain-show', id); },
  /** A Study state tile: the Brain tab, the 2D map, only that state's chips on. */
  showState(state: string): void { tell('kf:brain-state', state); },
  /** The live poll's `reads`: pages an AI app read in the last 90 s. The brain rings each (id, ts) once. */
  reads(rows: ReadRow[]): void { document.dispatchEvent(new CustomEvent('kf:brain-reads', { detail: rows })); },
};
export type ReadRow = { id: string; app: string; ts: string };

// The Focus button of a row: one page at a time. D2 draws the lens; here only which page is chosen.
export const lens = createStore({ id: null as string | null });
export const toggleLens = (id: string) => lens.set({ id: lens.get().id === id ? null : id });
export const clearLens = () => lens.set({ id: null });
// Esc clears the lens when nothing else took it (the shell's escape stack leaves the event un-prevented)
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && lens.get().id && !e.defaultPrevented) clearLens(); });
