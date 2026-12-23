import { createStore } from '../../store';
import { LOOK_DEFAULT, LOOK_KEY, lookStyle, packLook, parseLook, type BrainLook } from './lookrules';

// The Brain's look (Appearance), the store and the page side: the pure rules are lookrules.ts. The Appearance page (another document) writes it; the
// dashboard reads it at load and again on a `storage` event, so an open Brain follows. html[data-brain-tone] tells the CSS (brain.css) the colour set.
export * from './lookrules';
const read = () => { try { return localStorage.getItem(LOOK_KEY); } catch { return null; } /* storage blocked */ };
export const brainLook = createStore<BrainLook>(parseLook(read()));

// html[data-brain-tone] tells the CSS (brain.css, the map and the List) which colour set the cluster tokens take
const paint = () => { if (typeof document !== 'undefined') document.documentElement.dataset.brainTone = brainLook.get().tone; };
paint();

export function setBrainLook(part: Partial<BrainLook>) {
  const next = { ...brainLook.get(), ...part };
  try {
    const s = packLook(read(), next);
    if (s) localStorage.setItem(LOOK_KEY, s); else localStorage.removeItem(LOOK_KEY);
  } catch { /* not kept: it lasts until the page closes */ }
  brainLook.set(next);
  paint();
}

if (typeof addEventListener === 'function') {
  addEventListener('storage', (e) => {
    if (e.key !== LOOK_KEY && e.key !== null) return;
    brainLook.set(parseLook(read()));
    paint();
  });
}
