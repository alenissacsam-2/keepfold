import { t } from './i18n';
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
export const reopen = () => document.getElementById('root')?.dataset.reopen || t('Run keepfold app again to reopen it.');

/** The app is gone: the banner shows, the shell goes inert, polling stops, the eyes sleep. */
export function gone(text?: string) {
  app.set({ gone: text ?? (app.get().gone || t('The Keepfold app has stopped. {reopen}', { reopen: reopen() })) });
}

// a 409 means another job holds the slot: job.ts shows it (poll(true)); set there to avoid a cycle
export const hooks = { onBusy: () => {} };

// eslint-disable-next-line @typescript-eslint/no-explicit-any
/** `raw`: a GET whose answer is a file (the snapshot download): the blob and the name the app gave it. `quiet`: a failure only throws; it never shows the app-has-stopped banner (a probe that may fail). */
export async function api<R = any>(path: string, body?: unknown, raw = false, quiet = false): Promise<R> {
  let r: Response;
  try {
    r = await fetch(path, body === undefined
      ? { headers: { 'X-Keepfold-Token': T } }
      : body instanceof Blob // a File goes as its own bytes, named in a header (the import upload)
        ? { method: 'POST', headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/octet-stream', 'X-Keepfold-Name': encodeURIComponent((body as File).name || '') }, body }
        : { method: 'POST', headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch {
    if (!quiet) gone();
    throw new Error('The app is not answering.');
  }
  if (raw && r.ok) return { blob: await r.blob(), name: /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '')?.[1] ?? null } as R;
  let data: { error?: string } = {};
  try {
    data = await r.json();
  } catch {
    /* no body */
  }
  if (r.status === 401 && !quiet) gone(t('This page lost its key. {reopen}', { reopen: reopen() }));
  if (r.status === 409 && !quiet) hooks.onBusy();
  if (!r.ok) throw new Error(data.error || t('The app answered {status}.', { status: String(r.status) }));
  return data as R;
}

export const download = (path: string) => api<{ blob: Blob; name: string | null }>(path, undefined, true);
