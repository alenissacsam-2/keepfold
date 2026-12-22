import { api, embedded } from './api';
import { hashOf, isSection, parseHash, type PageId } from './sections';
import { createStore } from './store';
import { leave } from './shell/scroll';

// Hash routes, as app.js's show/showNow (INVENTORY 2.0): a click is pushState and moves focus to
// the page's h1; anything else is replaceState and leaves focus alone. A page is a section body or the settings index (sections.ts).
export const route = createStore({ current: null as PageId | null, focusSeq: 0 });
let landing = false; // Status opened in place of the app's own choice (its answer may move us)

export function show(s: string, focus = false) {
  if (focus) landing = false; // the user chose: the answer does not move them
  const id: PageId = parseHash(s) ?? 'status';
  try {
    sessionStorage.setItem('keepfold.section', id);
  } catch {
    /* storage off */
  }
  const hash = hashOf(id);
  if (location.hash !== hash) history[focus ? 'pushState' : 'replaceState'](null, '', hash);
  const next = { current: id, focusSeq: focus ? route.get().focusSeq + 1 : route.get().focusSeq };
  if (focus) leave(route.get().current); // the page's scroll is remembered for a way back (shell/scroll.ts)
  route.set(next);
}

// the story page keeps its own hash: no route is chosen there
const LAB = '#shell-story';

/** Boot order: #import-claude, a valid hash, the tab's last page, else Status with landing. */
export function boot(): () => void {
  if (location.hash === LAB) {
    route.set({ current: 'status' });
    return () => {};
  }
  const want = parseHash(location.hash.slice(1));
  let last: string | null = null;
  try {
    last = sessionStorage.getItem('keepfold.section');
  } catch {
    /* storage off */
  }
  if (want) show(want);
  else if (last && parseHash(last)) show(last);
  else {
    landing = true;
    show('status');
    land();
  }
  const pop = () => {
    const s = parseHash(location.hash.slice(1)) ?? 'status'; // a name that is no page is Status
    if (s !== route.get().current) show(s, true); // Back switches pages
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
