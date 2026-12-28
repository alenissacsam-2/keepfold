import { api, embedded } from './api';
import { hashOf, isSection, parseHash, type PageId } from './sections';
import { createStore } from './store';
import { groupOf, knowApp, where } from './shell/nav';
import { leave, leaveGroup, own } from './shell/scroll';

// Hash routes, as app.js's show/showNow (INVENTORY 2.0): a click is pushState and moves focus to
// the page's h1; anything else is replaceState and leaves focus alone. A page is a section body or the settings index (sections.ts).
knowApp((name) => parseHash(name) !== null); // the address names an app page: the document's group follows it (shell/nav.ts)
where.set({ g: groupOf(location.hash) });
export const route = createStore({ current: null as PageId | null, focusSeq: 0 });
own('app', () => route.get().current);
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
  const crossing = where.get().g !== 'app'; // from the dashboard group: its place is saved under the dashboard's name
  if (crossing) leaveGroup(where.get().g);
  else if (focus) leave(route.get().current); // the page's scroll is remembered for a way back (shell/scroll.ts)
  route.set(next);
  if (crossing) where.set({ g: 'app' });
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
  if (groupOf(location.hash) === 'dash') { /* Home, Brain or Study: the dashboard router shows it, this one only listens */ }
  else if (want) show(want);
  else if (last && parseHash(last)) show(last);
  else {
    landing = true;
    show('status');
    land();
  }
  const pop = () => {
    if (groupOf(location.hash) === 'dash') return; // Home, Brain, Study: the dashboard router
    const s = parseHash(location.hash.slice(1)) ?? 'status'; // a name that is no page is Status
    if (s !== route.get().current || where.get().g !== 'app') show(s, true); // Back switches pages
  };
  addEventListener('popstate', pop);
  addEventListener('hashchange', pop); // a plain #chat link, even where a fragment sends no popstate
  return () => { removeEventListener('popstate', pop); removeEventListener('hashchange', pop); };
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
