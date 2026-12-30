import { t } from './i18n';
import { jobLabel } from './jobnames';
import { api, hooks } from './api';
import { app } from './state';
import { toast } from './feedback';
import { createStore, useStore } from './store';

// The job line's logic, ported from app.js (INVENTORY R18): one job at a time, polled every
// 600 ms while one runs, paused while the tab is hidden, a 15 s look for jobs this page did not
// start, the line hides 8 s after one ends. What each section does when its own job ends is
// Phase 3's; here a failed job shows its error once, in a toast.
type Progress = { step: number; steps: number; label: string; pct: number; overall: number; eta_s?: number | null };
export type Job = {
  name: string; section?: string; running: boolean; cancellable?: boolean; line?: string; seconds: number;
  error?: string | null; result?: { cancelled?: boolean; need?: string; error?: string; ok?: boolean; needs_passphrase?: boolean; no_backup?: boolean } | null; progress?: Progress | null;
};
export type JobView = { j: Job; word: string; kind: 'running' | 'ok' | 'bad' | 'ended' };
export const jobs = createStore({ view: null as JobView | null });

/** The name of the job running now, or null: a job button waits for it (the server runs one job at a time). */
export function useJobWait(): string | null {
  const v = useStore(jobs).view;
  return v?.j.running ? v.j.name : null;
}

export function jobWord(j: Job): string {
  const r = j.result || {};
  return j.error ? 'failed' : r.cancelled ? 'cancelled' : r.need === 'embed' ? 'stopped: needs the search model'
    : r.need === 'voice' ? 'stopped: needs the speech model' : r.error === 'no_answer' ? 'no answer'
    : r.needs_passphrase ? 'stopped: needs its passphrase' : r.no_backup ? 'stopped: no backup yet'
    : r.error ? 'stopped: needs setup' : r.ok === false ? 'failed' : 'done';
}
export function stepText(p: Progress): string {
  const s = p.eta_s;
  const left = s == null ? '' : s < 60 ? t(', less than a minute left')
    : s < 3600 ? t(', about {n} min left', { n: Math.round(s / 60) }) : t(', about {n} h left', { n: Math.round(s / 3600) });
  return t('Step {step} of {steps}, {label}, {pct}%{left}', { step: p.step, steps: p.steps, label: p.label, pct: p.pct, left });
}
// the English words are the keys the logic reads (done, failed); the line shows them translated
const WORDS: Record<string, string> = {
  failed: t('failed'), cancelled: t('cancelled'), 'stopped: needs the search model': t('stopped: needs the search model'),
  'stopped: needs the speech model': t('stopped: needs the speech model'), 'no answer': t('no answer'),
  'stopped: needs its passphrase': t('stopped: needs its passphrase'), 'stopped: no backup yet': t('stopped: no backup yet'),
  'stopped: needs setup': t('stopped: needs setup'), done: t('done'),
};
export const jobWordText = (w: string) => WORDS[w] ?? w;
// a backup test that could not run (sealed, none yet) stopped; it did not fail: no error toast
export const jobFailed = (j: Job) => {
  const r = j.result || {};
  return !!j.error || (r.ok === false && !r.cancelled && !r.need && !r.needs_passphrase && !r.no_backup);
};

let polling = false, pollAgain = false, hideTimer = 0;
const dead = () => !!app.get().gone;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
// resolves once the page shows (now if it does): hidden (the tray, minimised), nothing polls
const shown = () => new Promise<void>((r) => {
  if (!document.hidden) return r();
  const on = () => {
    if (!document.hidden) {
      document.removeEventListener('visibilitychange', on);
      r();
    }
  };
  document.addEventListener('visibilitychange', on);
});

const idle = () => jobs.set({ view: null });
function showJob(j: Job) {
  clearTimeout(hideTimer);
  const word = jobWord(j);
  jobs.set({ view: { j, word, kind: j.running ? 'running' : word === 'done' ? 'ok' : word === 'failed' ? 'bad' : 'ended' } });
}
/** Listeners for a job that ended: a section reloads or reads its result (Phase 3). */
export const onJobEnd: ((j: Job) => void)[] = [];
function finish(j: Job) {
  // Joining a computer shows its error under its own row (routes/devices.py), so no toast
  if (jobFailed(j) && j.name !== 'Joining a computer') toast.error(j.error || t('{name}: failed.', { name: jobLabel(j.name) })); // shown once here; the line says only "failed"
  onJobEnd.forEach((f) => f(j));
  hideTimer = window.setTimeout(idle, 8000);
}

// initial: only a job still running (on open, the periodic look, a busy refusal); a job this page
// started while a look is under way is followed once that look ends, never dropped
export async function poll(initial = false): Promise<void> {
  if (polling) {
    if (!initial) pollAgain = true;
    return;
  }
  polling = true;
  try {
    for (;;) {
      if (pollAgain) {
        pollAgain = false;
        initial = false;
      }
      const v = await api<{ job?: Job | null }>('/api/job');
      const j = v.job;
      if (!j || (initial && !j.running)) break; // on open: only a job still running
      initial = false;
      showJob(j);
      if (!j.running) {
        finish(j);
        break;
      }
      await sleep(600);
      await shown();
    }
  } catch {
    /* the app stopped: gone() said so */
  } finally {
    polling = false;
    if (pollAgain && !dead()) {
      pollAgain = false;
      void poll();
    }
  }
}
hooks.onBusy = () => void poll(true);

export const cancelJob = () => api('/api/job/cancel', {}).catch((e: Error) => toast.error(e.message));
