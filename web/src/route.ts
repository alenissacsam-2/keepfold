import { api, embedded } from './api';
import { isSection, type SectionId } from './sections';
import { createStore } from './store';

// Hash routes, as app.js's show/showNow (INVENTORY 2.0): a click is pushState and moves focus to
// the section's h1; anything else is replaceState and leaves focus alone.
export const route = createStore({ current: null as SectionId | null, focusSeq: 0 });
let landing = false; // Status opened in place of the app's own choice (its answer may move us)

export function show(s: string, focus = false) {
  if (focus) landing = false; // the user chose: the answer does not move them
  const id: SectionId = isSection(s) ? s : 'status';
  try {
    sessionStorage.setItem('keepfold.section', id);
  } catch {
    /* storage off */
  }
  if (location.hash !== '#' + id) history[focus ? 'pushState' : 'replaceState'](null, '', '#' + id);
  route.set({ current: id, focusSeq: focus ? route.get().focusSeq + 1 : route.get().focusSeq });
}

// the story page keeps its own hash: no route is chosen there
const LAB = '#shell-story';

/** Boot order: #import-claude, a valid hash, the tab's last section, else Status with landing. */
export function boot(): () => void {
  if (location.hash === LAB) {
    route.set({ current: 'status' });
    return () => {};
  }
  const want = location.hash.slice(1);
  let last: string | null = null;
  try {
    last = sessionStorage.getItem('keepfold.section');
  } catch {
    /* storage off */
  }
  if (want === 'import-claude') show('setup');
  else if (isSection(want)) show(want);
  else if (last && isSection(last)) show(last);
  else {
    landing = true;
    show('status');
    land();
  }
  const pop = () => {
    const s = location.hash.slice(1);
    if (s !== route.get().current) show(s, true); // Back switches sections
  };
  addEventListener('popstate', pop);
  return () => removeEventListener('popstate', pop);
}

// Status's first answer names where this page should open (Setup until it is done)
function land() {
  const go = (l?: string) => {
    if (landing && l && l !== 'status' && isSection(l)) show(l);
    landing = false;
  };
  const snap = embedded();
  if (snap) go(snap.land);
  else api<{ land?: string }>('/api/status').then((d) => go(d.land), () => {});
}
