import { app } from './state';

const KEY = 'keepfold.key';

// The key arrives once as ?t= (the opened link), stays in this tab's sessionStorage, and the
// address bar is cleaned; every call sends it as X-Keepfold-Token (as /manage's app.js does).
function readKey(): string {
  let key = new URLSearchParams(location.search).get('t') ?? '';
  try {
    if (key) sessionStorage.setItem(KEY, key);
    else key = sessionStorage.getItem(KEY) ?? '';
  } catch {
    /* storage blocked: reopen the printed link after a reload */
  }
  history.replaceState(null, '', location.pathname + location.hash);
  return key;
}
export const T = readKey();

// the snapshot has no server: its data is a JSON block in the page, and nothing is fetched
export function embedded(): { land?: string } | null {
  const el = document.getElementById('data');
  return el ? (JSON.parse(el.textContent ?? '{}') as { land?: string }) : null;
}

// how this user reopens the app: the server says (the Start menu for an installer install)
const reopen = () => document.getElementById('root')?.dataset.reopen || 'Run keepfold app again to reopen it.';

/** The app is gone: the banner shows, the shell goes inert, polling stops, the eyes sleep. */
export function gone(text?: string) {
  app.set({ gone: text ?? (app.get().gone || `The Keepfold app has stopped. ${reopen()}`) });
}

// a 409 means another job holds the slot: job.ts shows it (poll(true)); set there to avoid a cycle
export const hooks = { onBusy: () => {} };

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function api<R = any>(path: string, body?: unknown): Promise<R> {
  let r: Response;
  try {
    r = await fetch(path, body === undefined
      ? { headers: { 'X-Keepfold-Token': T } }
      : { method: 'POST', headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch {
    gone();
    throw new Error('The app is not answering.');
  }
  let data: { error?: string } = {};
  try {
    data = await r.json();
  } catch {
    /* no body */
  }
  if (r.status === 401) gone('This page lost its key. ' + reopen());
  if (r.status === 409) hooks.onBusy();
  if (!r.ok) throw new Error(data.error || `The app answered ${r.status}.`);
  return data as R;
}

/** A raw GET with the key header (the snapshot download): the blob and the file name the app gave. */
export async function download(path: string): Promise<{ blob: Blob; name: string | null }> {
  const r = await fetch(path, { headers: { 'X-Keepfold-Token': T } });
  if (!r.ok) throw new Error(`The app answered ${r.status}.`);
  const m = /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '');
  return { blob: await r.blob(), name: m ? m[1] : null };
}
