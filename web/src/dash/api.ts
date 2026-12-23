import { t } from '../i18n';
import { LIVE } from './mode';

// The dashboard's own calls: the app's key as the app's other pages keep it (from the link once,
// then this tab's sessionStorage), sent as X-Keepfold-Token. Unlike the app's api.ts this never
// raises the full-page "gone" banner: the dashboard keeps working read-only when the app is gone, and
// says so with a header chip plus a toast. A refused key (401, 403) throws an error marked `key`.
let KEY = '';
if (LIVE) {
  KEY = new URLSearchParams(location.search).get('t') || '';
  try {
    if (KEY) sessionStorage.setItem('keepfold.key', KEY);
    else KEY = sessionStorage.getItem('keepfold.key') || '';
  } catch {
    /* storage off */
  }
  history.replaceState(null, '', location.pathname + location.hash); // the key leaves the address bar
}

export class ApiError extends Error {
  key: boolean;
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.key = status === 401 || status === 403;
    this.status = status;
  }
}

// The one fetch of the dashboard (a test counts it): JSON in, JSON out; dstream hands back the
// response itself, for the quick chat's NDJSON body.
async function call(path: string, body?: unknown, keep = false): Promise<Response> {
  const r = await fetch(path, body === undefined
    ? { headers: { 'X-Keepfold-Token': KEY }, cache: keep ? 'default' : 'no-store' }
    : { method: 'POST', headers: { 'X-Keepfold-Token': KEY, 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!r.ok) {
    let d: { error?: unknown } = {};
    try {
      d = await r.json();
    } catch {
      /* no body */
    }
    // the app's own words when it gives them (409: "Wait: Importing is still running.")
    throw new ApiError(typeof d.error === 'string' && d.error ? d.error : t('The app answered {status}.', { status: String(r.status) }), r.status);
  }
  return r;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function dapi<R = any>(path: string, body?: unknown): Promise<R> {
  return (await call(path, body)).json();
}

/** A GET the browser may keep (the mesh: its URL names its bytes, the server answers a repeat with 304). */
export async function dcached<R = unknown>(path: string): Promise<R> {
  return (await call(path, undefined, true)).json();
}

export const dstream = (path: string, body: unknown): Promise<Response> => call(path, body);
