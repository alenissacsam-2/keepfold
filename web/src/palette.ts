/* The action registry behind the palette (AppPalette.tsx). The palette runs actions, not only navigation: a screen adds its own
   with registerAction (and removes them with the function it returns), so Chat can register "Ask about this note" and Business
   "Switch space". Rows are grouped by verb. An action is { id, title, verb, keywords?, run, when? }; `when` hides it (Switch space
   shows only for a Business with more than one space). Recents are the last five ids run, kept in localStorage. */
import { post } from './actions';
import { toast } from './feedback';
import { show } from './route';
import { GROUPS, HOME, META, type NavId } from './sections';
import { app } from './state';
import { createStore } from './store';

export type PaletteAction = { id: string; title: string; verb: string; keywords?: string; run: () => void; when?: () => boolean };

export const paletteUi = createStore({ open: false });
export const openPalette = () => paletteUi.set({ open: true });
export const closePalette = () => paletteUi.set({ open: false });

const registry = new Map<string, PaletteAction>();
const version = createStore({ v: 0 });
export const registryVersion = version;
export function registerAction(a: PaletteAction): () => void {
  registry.set(a.id, a);
  version.set({ v: version.get().v + 1 });
  return () => {
    if (registry.get(a.id) === a) registry.delete(a.id);
    version.set({ v: version.get().v + 1 });
  };
}
export const actions = () => [...registry.values()].filter((a) => !a.when || a.when());

const RECENT = 'keepfold-palette-recents';
export function recents(): string[] {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT) || '[]');
    return Array.isArray(v) ? v.filter((x) => typeof x === 'string').slice(0, 5) : [];
  } catch {
    return [];
  }
}
export function remember(id: string) {
  try {
    localStorage.setItem(RECENT, JSON.stringify([id, ...recents().filter((x) => x !== id)].slice(0, 5)));
  } catch {
    /* storage off */
  }
}

// the desktop app owns the quick capture box (the hotkey's window); a browser tab has none, so say so
export async function capture() {
  const r = await post<{ shown?: boolean }>('/api/window/capture');
  if (r && !r.shown) toast('Quick capture opens in the Keepfold window.');
}

const go = (id: NavId) => () => (id === 'home' ? location.assign('/') : show(id, true));
registerAction({ id: 'add-note', verb: 'Capture', title: 'Add a note', keywords: 'quick capture write save', run: () => void capture() });
registerAction({ id: 'start-review', verb: 'Review', title: 'Start review', keywords: 'needs you cards approve', run: go('review') });
registerAction({ id: 'wrap-up', verb: 'Review', title: 'Open today’s wrap-up', keywords: 'today tonight close the day', run: go('tonight') });
registerAction({ id: 'test-recall', verb: 'Test', title: 'Test recall', keywords: 'ask x-ray told apps', run: go('xray') });
registerAction({ id: 'open-connect', verb: 'Open', title: 'Open Settings, Connect AI apps', keywords: 'connect claude chatgpt cursor', run: go('connect') });
registerAction({ id: 'export', verb: 'Export', title: 'Export or back up notes', keywords: 'backup folder dashboard', run: go('vault') });
for (const g of GROUPS) {
  for (const id of g.items) {
    const title = id === 'home' ? HOME.title : META[id].title;
    registerAction({ id: 'go-' + id, verb: 'Go to', title, keywords: id, run: go(id), when: id === 'business' ? () => app.get().edition === 'business' : undefined });
  }
}
