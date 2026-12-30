/* An import's life, said in one chip and one sentence: queued, forming, searchable now, done, delayed or failed. Built only from what the
   app already reports about the job (its running flag, its step, its result counts, its error and the need it stops on), so nothing here
   is a guess about the data. "Forming" is the import's own steps (reading, saving, checking titles, writing day pages, updating search);
   "searchable now" is an import that ended with day pages written and no local model to write their summaries yet.
   Counts and fixed words only: a browsing page, title or address is never read here. */
import { tn, t } from '../i18n';
import { jobLabel } from '../jobnames';
import { jobFailed, onJobEnd, type Job } from '../job';
import { createStore } from '../store';

type LifeKind = 'queued' | 'forming' | 'searchable' | 'done' | 'delayed' | 'failed';
export type Life = { kind: LifeKind; word: string; title: string; sentence: string; fix?: 'retry' | 'embed' };

/** The jobs that bring browsing in. */
export const isImport = (name: string) => name === 'Importing past history' || name === 'Processing browsing';
export const lastImport = createStore({ j: null as Job | null });
onJobEnd.push((j) => { if (isImport(j.name)) lastImport.set({ j }); });

const n = (x: unknown) => (typeof x === 'number' && isFinite(x) ? x : null);

export function lifeOf(j: Job): Life {
  if (j.running) {
    const p = j.progress;
    if (!p && !j.line) return { kind: 'queued', word: t('Queued'), title: jobLabel(j.name), sentence: t('Waiting to start. It begins in a moment.') };
    return { kind: 'forming', word: t('Forming'), title: jobLabel(j.name), sentence: p ? t('Step {step} of {steps}: {label}. {pct}% of this step.', { step: String(p.step), steps: String(p.steps), label: p.label, pct: String(p.pct) }) : t('Under way.') };
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const r = (j.result || {}) as any, c = (r.counts || {}) as Record<string, unknown>;
  if (jobFailed(j)) return { kind: 'failed', word: t('Failed'), title: jobLabel(j.name), sentence: t('It did not finish. What was already saved is safe; try it again.'), fix: 'retry' };
  if (r.need === 'embed') return { kind: 'delayed', word: t('Delayed'), title: jobLabel(j.name), sentence: t('It needs the search model first. Download it and run the import again.'), fix: 'embed' };
  if (r.cancelled) return { kind: 'delayed', word: t('Delayed'), title: jobLabel(j.name), sentence: t('Stopped. What was read is saved, and the next import goes on from there.'), fix: 'retry' };
  if (r.ok === false || r.error) return { kind: 'delayed', word: t('Delayed'), title: jobLabel(j.name), sentence: t('It stopped before it could run. Check Setup, then run it again.'), fix: 'retry' };
  const days = n(c.days_written);
  if (days === 0) return { kind: 'done', word: t('Done'), title: jobLabel(j.name), sentence: t('Nothing new since the last import.') };
  if (days !== null && c.local_model_used === false) return { kind: 'searchable', word: t('Searchable now'), title: jobLabel(j.name), sentence: tn(days, '{n} day page is in search now. Its summary forms later, when the local model is idle.', '{n} day pages are in search now. Their summaries form later, when the local model is idle.') };
  return { kind: 'done', word: t('Done'), title: jobLabel(j.name), sentence: days !== null ? tn(days, '{n} day page written.', '{n} day pages written.') : t('Finished.') };
}
