import { toast } from '../../feedback';
import { t } from '../../i18n';
import { createStore, useStore } from '../../store';
import { dapi } from '../api';
import { LIVE } from '../mode';
import { pollNow } from '../store';

// The unsure list (GET and POST /api/study/unsure): topics the student left "not sure" or skipped, a fold of the log on the server, so this store only holds what the
// server last said. Marking never touches progress or levels. Live only: a snapshot has no app to write the mark.
export type UnsureItem = { concept: string; title: string; reason: 'unsure' | 'skipped'; track: string | null; day: string };

const unsure = createStore({ items: [] as UnsureItem[] });
export const useUnsure = () => useStore(unsure).items;

/** Ask the app for the list now (when a page opens and when the dashboard data moves: a checked pass can clear a topic). */
export async function loadUnsure(): Promise<void> {
  if (!LIVE) return;
  try {
    unsure.set({ items: (await dapi<{ items: UnsureItem[] }>('/api/study/unsure')).items ?? [] });
  } catch {
    /* the list keeps what it had; the page is not blocked by it */
  }
}

async function send(concept: string, action: 'add' | 'remove'): Promise<boolean> {
  try {
    unsure.set({ items: (await dapi<{ items: UnsureItem[] }>('/api/study/unsure', { concept, action, ...(action === 'add' ? { reason: 'unsure' } : {}) })).items });
    void pollNow();
    return true;
  } catch (e) {
    toast.error((e as Error).message);
    return false;
  }
}

/** "Not sure / Skip for now": the line the AI apps say too, with an Undo that takes the mark back. */
export async function markUnsure(concept: string): Promise<void> {
  if (await send(concept, 'add')) toast(t('Added to your unsure list'), { action: [t('Undo'), () => void send(concept, 'remove')], long: true });
}

/** The Remove button on a listed topic. */
export async function removeUnsure(concept: string): Promise<void> {
  if (await send(concept, 'remove')) toast.ok(t('Removed from your unsure list'));
}
