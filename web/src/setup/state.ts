/* Setup's in-memory state (INVENTORY R5, 7.3): what outlives a redraw and a visit to another section. No storage.
   opened / skipped: the steps the user opened or skipped; model / runner: the Local model step's picks; more: its
   "More sizes"; guide: the history guide in front (one at a time). The history job's end and the notes-folder job's end
   are read here, as app.js's finish() read them. */
import { api, T } from '../api';
import { post, job } from '../actions';
import { toast } from '../feedback';
import { t } from '../i18n';
import { onJobEnd, poll } from '../job';
import { loadSection } from '../lifecycle';
import { show } from '../route';
import { createStore } from '../store';

export type Guide = {
  source: string; step: 1 | 2 | 3; upload?: string | null; path?: string | null; busy?: string | null; wait?: 'preview' | 'import' | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  preview?: any; tier?: string; done?: any; error?: string | null;
};

const arrival = typeof location === 'undefined' ? '' : location.hash; // Home's claude.ai reminder lands on #import-claude
export const ui = createStore({
  opened: new Set<string>(arrival === '#import-claude' ? ['history'] : []),
  skipped: new Set<string>(),
  model: null as string | null,
  runner: null as string | null,
  more: false,
  guide: (arrival === '#import-claude' ? { source: 'claude', step: 1 } : null) as Guide | null,
});

export const reload = () => loadSection('setup');
export const setOpened = (id: string, on: boolean) => {
  const s = new Set(ui.get().opened);
  if (on) s.add(id); else s.delete(id);
  ui.set({ opened: s });
};
export const setGuide = (p: Partial<Guide> | null) => ui.set({ guide: p === null ? null : { ...(ui.get().guide as Guide), ...p } });

/** Skip or open a step. The server keeps a skipped Connect (the app then lands on Status); opening it un-skips. */
export async function skip(id: string, on: boolean, was: boolean) {
  const s = new Set(ui.get().skipped);
  if (on) s.add(id); else s.delete(id);
  ui.set({ skipped: s });
  if (id === 'connect' && was !== on) await post('/api/setup/skip', { skipped: on });
  await reload();
}

/* ---- the notes folder job: a toast when it ends (finish(): "Keepfold now uses ...") ---- */
let vaultMine = false;
/** POST /api/setup/vault {path}: Setup's and the welcome guide's own job. */
export async function vaultJob(path: string) {
  vaultMine = true;
  const r = await job('/api/setup/vault', { path });
  if (!r) vaultMine = false;
  return r;
}
onJobEnd.push((j) => {
  if (!vaultMine || j.name !== 'Setting up the vault') return;
  vaultMine = false;
  const r = j.result as { ok?: boolean; vault?: string; reconnect?: boolean } | null;
  if (j.error || !r || !r.vault) return;
  if (r.reconnect) toast(t('Keepfold now uses {vault}. Your AI apps still use your old folder. Open Connect AI apps and click Apply to move them.', { vault: r.vault }), { long: true, action: [t('Open Connect AI apps'), () => show('connect', true)] });
  else toast.ok(t('Keepfold now uses {vault}.', { vault: r.vault }));
});

/* ---- the history guide (guidePanel's state machine) ---- */
const g = () => ui.get().guide as Guide;
const guideSrc = () => ({ source: g().source, ...(g().upload ? { upload: g().upload } : { path: g().path }) });
export async function guided(path: string, wait: 'preview' | 'import', extra: Record<string, unknown> = {}) {
  setGuide({ error: null, wait });
  try {
    await api(path, { ...guideSrc(), ...extra });
    void poll();
  } catch (e) {
    setGuide({ wait: null, error: (e as Error).message });
  }
  void reload();
}
export function check() {
  setGuide({ step: 3, preview: null, done: null });
  return guided('/api/import/preview', 'preview');
}
onJobEnd.push((j) => {
  const gd = ui.get().guide;
  if (!gd || !gd.wait || j.section !== 'setup') return; // a guided import's own job: shown in its panel
  const w = gd.wait;
  if (w === 'preview' && j.error) setGuide({ wait: null, error: j.error, upload: null });
  else if (w === 'preview') setGuide({ wait: null, preview: j.result });
  else setGuide({ wait: null, done: j, upload: j.result && j.result.need ? gd.upload : null });
});

const MAX_UPLOAD = 4 * 2 ** 30;
export async function upload(f: File) {
  if (f.size > MAX_UPLOAD) {
    setGuide({ error: t('The file is larger than 4 GB; unzip it and paste the path of the file inside instead.') });
    return;
  }
  setGuide({ busy: t('Adding {name}…', { name: f.name }), error: null });
  try { // api() sends a File as its own bytes; over this computer's own port the send ends at once, so there is no percent to show
    const data = await api<{ upload?: string }>('/api/import/upload', f);
    setGuide({ upload: data.upload, path: null, busy: null });
    void check();
  } catch (e) {
    setGuide({ busy: null, error: (e as Error).message });
  }
}
// a file dropped beside the drop zone must not open in this tab
if (typeof window !== 'undefined') {
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => e.preventDefault());
}
