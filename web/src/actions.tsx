import { t, tn } from './i18n';
import { api, gone, reopen } from './api';
import { app } from './state';
import { confirmDialog, toast } from './feedback';
import { poll } from './job';
import { loadSection } from './lifecycle';
import { route } from './route';
import { receiptText, type Said } from './receiptText';

// POST helper (app.js's post): an error shows as a toast and the answer is null
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function post<R = any>(path: string, body?: unknown): Promise<R | null> {
  try {
    const r = await api<R>(path, body ?? {});
    if (EGRESS_POSTS.includes(path)) void egress(); // a switch the header badge names
    return r;
  } catch (e) {
    toast.error((e as Error).message);
    return null;
  }
}

/** Start a job (app.js job()): POST, the `disk` stop asks to continue anyway, then the job line follows it. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function job(path: string, body: Record<string, unknown> = {}): Promise<any> {
  const r = await post<{ disk?: string }>(path, body);
  if (r?.disk) {
    confirmDialog({ title: t('Not enough free space'), ok: t('Continue anyway'), body: <p className="soft">{r.disk}</p>, run: () => job(path, { ...body, override: true }) });
    return null;
  }
  if (r) void poll();
  return r;
}

/* ---- Local only (R16): GET /api/egress at boot and after a POST to a switch it names. The
   badge hides when the route fails or has no rows (an app without it). The dialog is Phase 3's. ---- */
const EGRESS_POSTS = ['/api/app/update-check', '/api/browse/cloud', '/api/phone/set', '/api/phone/forget'];
export const egress = () => api('/api/egress').then((d) => { app.set({ egress: d }); return d; }, () => { app.set({ egress: null }); return null; });

/* ---- the Needs you count for the rail, only once a vault exists (without one /api/review is 400) ---- */
export function reviewCount() {
  return api<{ vault?: boolean }>('/api/app/welcome').then((w) => {
    if (w.vault && route.get().current !== 'review') return api<{ count?: number }>('/api/review').then((d) => setReview(d.count), () => {});
    return undefined;
  }).catch(() => {});
}
export const setReview = (n?: number) => app.set({ review: Number(n) > 0 ? Number(n) : 0 });
export const setEdition = (e?: string) => app.set({ edition: ['student', 'personal', 'business'].includes(e ?? '') ? (e as string) : 'student' });

/* ---- Memory receipts (X3): a new receipt that holds a change toasts with Undo for the server's
   undo_for (an hour); the first answer after the page opens is only remembered ---- */
export type Receipt = Said & { id: string; toast?: boolean; undone?: boolean; events: unknown };
const seen = new Set<string>();
let ready = false;
const isoAgo = (s: number) => new Date(Date.now() - s * 1000).toISOString().slice(0, 19) + 'Z';
export function undoReceipt(r: Pick<Receipt, 'events'>) {
  return post<{ kept?: number }>('/api/receipts/undo', { events: r.events }).then((d) => {
    if (d) toast.ok(d.kept ? tn(d.kept, 'Undone. {n} change made since was kept.', 'Undone. {n} changes made since were kept.') : t('Undone.'));
    if (d && route.get().current === 'tonight') void loadSection('tonight'); // app.js: Saves redraws after an undo
    return !!d;
  });
}
export function receiptsTick() {
  api<{ receipts?: Receipt[]; undo_for?: number }>('/api/receipts?since=' + encodeURIComponent(isoAgo(3600))).then((d) => {
    if (!d || !Array.isArray(d.receipts)) return; // no vault yet
    const fresh = d.receipts.filter((r) => !seen.has(r.id));
    for (const r of d.receipts) seen.add(r.id);
    const first = !ready;
    ready = true;
    const r = fresh.find((x) => x.toast && !x.undone);
    if (first || !r) return; // the page just opened: only what is saved from now on
    const until = Date.now() + (Number(d.undo_for) || 3600) * 1000;
    toast(receiptText(r), { long: true, receipt: true, action: [t('Undo'), () => (Date.now() < until ? undoReceipt(r)
      : toast(t('Too late to undo here; the Saves list in Today’s wrap-up still can.')))] });
  }, () => {});
}

/* ---- A new AI app's first ask: its first keepfold_prime after this page opened toasts once, polled every 2 s ---- */
const opened = isoAgo(0);
const asked = new Set<string>();
export function asksTick() {
  api<{ asks?: { client: string; lines: number }[] }>('/api/receipts/asks?since=' + encodeURIComponent(opened), undefined, false, true).then((d) => {
    for (const a of d?.asks ?? []) {
      if (asked.has(a.client)) continue;
      asked.add(a.client);
      toast(tn(a.lines, '{app} just asked Keepfold and got {n} line.', '{app} just asked Keepfold and got {n} lines.', { app: a.client, n: a.lines }), { long: true, receipt: true });
    }
  }, () => {});
}

/** Quit: after the confirm (Stop Keepfold?), POST /api/quit, then the gone banner. */
export const quit = () => post('/api/quit', {}).then((r) => r && gone(t('The Keepfold app has stopped. You can close this tab. {reopen}', { reopen: reopen() })));
