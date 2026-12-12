/* Setup's in-memory state (INVENTORY R5, 7.3): what outlives a redraw and a visit to another section. No storage.
   opened / skipped: the steps the user opened or skipped; model / runner: the Local model step's picks; more: its
   "More sizes"; guide: the history guide in front (one at a time). The history job's end and the notes-folder job's end
   are read here, as app.js's finish() read them. */
import { api, T } from '../api';
import { post, job } from '../actions';
import { toast } from '../feedback';
import { onJobEnd, poll } from '../job';
import { loadSection } from '../lifecycle';
import { show } from '../route';
import { createStore } from '../store';

export type Guide = {
  source: string; step: 1 | 2 | 3; upload?: string | null; path?: string | null; busy?: string | null; wait?: 'preview' | 'import' | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  preview?: any; tier?: string; done?: any; error?: string | null; sent?: { loaded: number; total: number } | null;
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
const RECONNECT = 'Your AI apps still use your old folder. Open Connect AI apps and click Apply to move them.';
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
  if (r.reconnect) toast(`Keepfold now uses ${r.vault}. ${RECONNECT}`, { long: true, action: ['Open Connect AI apps', () => show('connect', true)] });
  else toast.ok(`Keepfold now uses ${r.vault}.`);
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
const mb = (n: number) => (n / 2 ** 20).toFixed(1);
export const sentText = (s: { loaded: number; total: number }) => `${Math.floor((100 * s.loaded) / (s.total || 1))}% · ${mb(s.loaded)} of ${mb(s.total)} MB`;
// XHR, not fetch: only XHR reports upload progress. The bar and its text change in place, never by a redraw.
function sendFile(f: File) {
  return new Promise<XMLHttpRequest>((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('POST', '/api/import/upload');
    x.setRequestHeader('X-Keepfold-Token', T);
    x.setRequestHeader('Content-Type', 'application/octet-stream');
    x.setRequestHeader('X-Keepfold-Name', encodeURIComponent(f.name));
    x.upload.onprogress = (e) => {
      const gd = ui.get().guide;
      if (!e.lengthComputable || !gd || !gd.sent) return;
      gd.sent.loaded = e.loaded;
      const bar = document.getElementById('up-bar') as HTMLProgressElement | null, txt = document.getElementById('up-text');
      if (bar) bar.value = e.loaded;
      if (txt) txt.textContent = sentText(gd.sent);
    };
    x.onload = () => resolve(x);
    x.onerror = () => reject(new TypeError('Failed to fetch'));
    x.send(f);
  });
}
export async function upload(f: File) {
  if (f.size > MAX_UPLOAD) {
    setGuide({ error: 'The file is larger than 4 GB; unzip it and paste the path of the file inside instead.' });
    return;
  }
  setGuide({ busy: `Adding ${f.name}…`, error: null, sent: { loaded: 0, total: f.size } });
  try {
    const x = await sendFile(f);
    let data: { upload?: string; error?: string } = {};
    try { data = JSON.parse(x.responseText); } catch { /* no body */ }
    if (x.status < 200 || x.status > 299) throw new Error(data.error || `The app answered ${x.status}.`);
    setGuide({ upload: data.upload, path: null, busy: null, sent: null });
    void check();
  } catch (e) {
    setGuide({ busy: null, sent: null, error: (e as Error).message });
  }
}
// a file dropped beside the drop zone must not open in this tab
if (typeof window !== 'undefined') {
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => e.preventDefault());
}

/* ---- the browsers' ticks (seedUntick, importTicked): browse.skip_profiles starts unticked, the user's clicks win after ---- */
export const untick = new Set<string>();
const seeded = new Set<string>();
type Src = { key: string; skip?: boolean };
export function seedUntick(hist: { sources: Src[] }) {
  for (const s of hist.sources) if (!seeded.has(s.key)) { seeded.add(s.key); if (s.skip) untick.add(s.key); }
}
export function importTicked(hist: { sources: Src[] }, from: string) { // only new visits: the import skips the days it has
  seedUntick(hist);
  const all = hist.sources.map((s) => s.key), keys = all.filter((k) => !untick.has(k));
  if (!keys.length) { toast('Tick at least one browser.'); return; }
  return job('/api/browse/import', { sources: keys, skip: all.filter((k) => untick.has(k)), from });
}
