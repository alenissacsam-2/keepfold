import { t } from './i18n';
import { RETRY_MS, WATCH_MS, watchUntilBack, withRetry } from './retry';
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

// a 409 means another job holds the slot: job.ts shows it (poll(true)); set there to avoid a cycle.
// onBack: the app answers again after the banner; App.tsx reloads what failed (set there: it knows the page)
export const hooks = { onBusy: () => {}, onBack: () => {} };

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
// Requests that failed once and have not settled: the "Reconnecting…" pill shows while there is one.
let retrying = 0;
const showReconnecting = () => app.set({ reconnecting: retrying > 0 });
// Any answer, even an error status, means the app is up; only a refused or reset connection rejects.
const ping = async () => {
  await fetch('/api/job', { headers: { 'X-Keepfold-Token': T }, cache: 'no-store' });
};
let pending: Promise<void> | null = null;
let watching = false;
let stopWatch: (() => void) | null = null;

/** True while the page is asking the app whether it is back (the banner may offer Try again). */
export const isWatching = () => watching;

/** Try again: ask the app now. When it answers, the banner goes and the page reloads what failed; if not, the banner stays. */
export async function tryAgain(): Promise<boolean> {
  try {
    await ping();
  } catch {
    return false;
  }
  stopWatch?.();
  watching = false;
  app.set({ gone: '' });
  hooks.onBack();
  return true;
}

/** A request got no answer. If the app answers a probe (retried `delays` times), only that request failed. If not, the banner
 *  shows and the page asks again every 5 s: when the app answers, the banner goes and the page reloads what failed. */
function lost(delays: number[]): Promise<void> {
  if (app.get().gone) return Promise.resolve(); // already stopped (Quit, a lost key): the banner says so
  pending ??= (async () => {
    try {
      await withRetry(ping, sleep, delays);
      return;
    } catch {
      /* the app is down */
    }
    const was = watching;
    watching = true; // before the banner draws, so it can offer Try again
    gone();
    if (was) return;
    stopWatch = watchUntilBack(() => ping().then(() => true, () => false), sleep, () => {
      watching = false;
      app.set({ gone: '' });
      hooks.onBack();
    }, WATCH_MS);
  })().finally(() => { pending = null; });
  return pending;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
/** `raw`: a GET whose answer is a file (the snapshot download): the blob and the name the app gave it. `quiet`: a failure only throws; it never retries and never shows the app-has-stopped banner (a probe that may fail).
 *  A GET that gets no answer is retried after 250, 750 and 1500 ms (the "Reconnecting…" pill shows meanwhile); a POST is never sent twice, since the
 *  first may have landed. Only when the app also fails a probe does the banner show. */
export async function api<R = any>(path: string, body?: unknown, raw = false, quiet = false): Promise<R> {
  const get = body === undefined;
  const init: RequestInit = get
    ? { headers: { 'X-Keepfold-Token': T } }
    : body instanceof Blob // a File goes as its own bytes, named in a header (the import upload)
      ? { method: 'POST', headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/octet-stream', 'X-Keepfold-Name': encodeURIComponent((body as File).name || '') }, body }
      : { method: 'POST', headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  let r: Response;
  let failed = false;
  const failedOnce = () => {
    if (failed) return;
    failed = true;
    retrying++;
    showReconnecting();
  };
  try {
    r = await withRetry(() => fetch(path, init), sleep, get && !quiet ? RETRY_MS : [], failedOnce);
  } catch {
    if (!quiet) {
      failedOnce();
      await lost(get ? [] : RETRY_MS);
    }
    throw new Error('The app is not answering.');
  } finally {
    if (failed) {
      retrying--;
      showReconnecting();
    }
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
