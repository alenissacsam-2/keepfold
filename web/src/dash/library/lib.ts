import { createStore } from '../../store';
import { t } from '../../i18n';
import { kindGroup } from '../brain/model';
import { show } from '../route';
import type { Page } from '../store';

// The Library's in-memory state (INVENTORY R21 `LIB`), kept here so other tabs can set it: the reader's tag chips,
// the brain inspector's "Show in Library" and a topic's. `box` is the text in the search box, `q` what the debounce let through.
export type Sort = 'date' | 'updated' | 'title';
export const PRESETS: [string, string][] = [['all', t('All')], ['project', t('Projects')], ['note', t('Notes')], ['decision', t('Decisions')],
  ['reading', t('Reading')], ['chat', t('Chats')], ['youtube', t('YouTube')], ['person', t('People')], ['topic', t('Topics')]];
export const STEP = 100;
export const lib = createStore({ box: '', q: '', preset: 'all', lobe: '', tag: '', sort: 'date' as Sort, shown: STEP });

export function inPreset(p: Page, k: string): boolean {
  if (k === 'all') return true;
  if (k === 'topic') return ((p.tags ?? []) as string[]).includes('topic');
  if (k === 'reading') return p.kind === 'resource' && kindGroup(p) === 'other';
  if (k === 'chat' || k === 'youtube') return kindGroup(p) === k;
  return p.kind === k;
}

/** Search the Library for this text (the inspector's "Show in Library"). */
export function libraryFind(text: string) {
  lib.set({ box: text, q: text.trim(), shown: STEP });
  show('library');
}
/** Pages with this tag (a #tag chip in the reader). */
export function setTag(t: string) {
  lib.set({ tag: t, shown: STEP });
  show('library');
}
/** Pages of this topic (the brain's topic inspector); '' lets the filter go. */
export function filterLibraryLobe(id: string) {
  lib.set({ lobe: id || '', shown: STEP });
  show('library');
}
