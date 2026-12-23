import { useEffect } from 'react';
import { api } from './api';
import { onJobEnd } from './job';
import { route } from './route';
import type { SectionId } from './sections';
import { app } from './state';
import { createStore, useStore } from './store';

/* The one section lifecycle (S-1, INVENTORY 2.0 "Load"): GET /api/<s> on every visit. The first
   time there is no content (two placeholder sheets); later the old content stays, dimmed and
   aria-busy, until the new answer replaces it. A failure replaces the body with a board "Not
   available" and Try again. Only the newest request for a section keeps its answer (a stale reply
   is dropped); an answer that lands after the user moved on is kept, in memory only. */
export type Entry = { data?: unknown; has: boolean; error: string; busy: boolean };
const NONE: Entry = { has: false, error: '', busy: false };
const cache = new Map<SectionId, Entry>();
const seq = new Map<SectionId, number>();
const bus = createStore({ v: 0 });
const put = (id: SectionId, e: Partial<Entry>) => {
  cache.set(id, { ...(cache.get(id) ?? NONE), ...e });
  bus.set({ v: bus.get().v + 1 });
};

/** A screen's own POST answered with the section's new view (Needs you): it replaces the cached answer. */
export const putSection = (id: SectionId, data: unknown) => put(id, { data, has: true, error: '' });
export const peekSection = (id: SectionId) => cache.get(id)?.data;

/** Ask for the section again (Try again, a refresh, after a job). `fresh`: Status asks every probe again. */
// asked before the first paint (main.tsx, firstpaint.ts): the screen's first mount takes that answer, or the one still on its way, instead of asking again
const warm = new Set<SectionId>();
export function preloadSection(id: SectionId): Promise<void> {
  warm.add(id);
  return loadSection(id);
}

export function loadSection(id: SectionId, fresh = false): Promise<void> {
  const n = (seq.get(id) ?? 0) + 1;
  seq.set(id, n);
  put(id, { busy: true, error: '' });
  const mine = () => seq.get(id) === n;
  return api('/api/' + id + (fresh ? '?fresh=1' : '')).then(
    (d) => {
      if (!mine()) return; // a newer request owns the answer
      put(id, { data: d, has: true, busy: false }); // kept even when the user moved on: the next visit draws it at once
    },
    (e: Error) => {
      if (!mine()) return;
      if (app.get().gone || route.get().current !== id) put(id, { busy: false });
      else put(id, { error: e.message, busy: false });
    },
  );
}

export function useSection(id: SectionId, active: boolean): { entry: Entry; reload: () => Promise<void> } {
  useStore(bus);
  useEffect(() => {
    if (!active) return;
    const e = cache.get(id);
    if (!(warm.delete(id) && (e?.has || e?.busy))) void loadSection(id);
    // a job that ended reloads the section on show (app.js finish())
    const f = () => void loadSection(id);
    onJobEnd.push(f);
    return () => {
      onJobEnd.splice(onJobEnd.indexOf(f), 1);
    };
  }, [id, active]);
  return { entry: cache.get(id) ?? NONE, reload: () => loadSection(id) };
}
