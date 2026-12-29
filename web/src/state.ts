import { t } from './i18n';
import { createStore } from './store';

export type EgressRow = { on?: boolean | null; loopback?: boolean; module?: string; dest?: string; what?: string; when?: string; switch?: string; last_run?: string | null };
export type Space = { id: string; name: string; access: string; count: number };
export type Egress = { rows?: EgressRow[]; apps?: number };

// Page-wide state: the banner text once the app is gone, the edition (Business shows only for
// business), the Needs you count, the Local badge's answer.
export const app = createStore({
  gone: '',
  reconnecting: false, // a request failed and is being retried (the page head says so)
  edition: 'student',
  review: 0,
  spaces: [] as Space[], // the Business server's spaces (SpaceSlot shows only with more than one)
  space: '',
  egress: null as Egress | null,
});

// What the Business screen did last (R10 sets it; Status's Edition card says it).
export const biz = createStore({ choice: null as string | null });

// [id, name, what] as app.js's EDITIONS (Status's Edition card, About you's picker).
export const EDITIONS: [string, string, string][] = [
  ['student', t('Keepfold Tutor'), t('For studying: a teacher and friend that grows with you. It knows what you know, what you don’t, and what is due.')],
  ['personal', t('My own life and work'), t('One brain every AI app plugs into.')],
  ['business', t('My team or company'), t('Everything in Personal, plus a team server your firm’s AI apps share.')],
];

const SPACE = 'keepfold-space';
export function setSpace(id: string) {
  app.set({ space: id });
  try {
    localStorage.setItem(SPACE, id);
  } catch {
    /* storage off */
  }
}
export function setSpaces(list?: unknown) {
  const spaces = Array.isArray(list) ? (list as Space[]).filter((s) => s && typeof s.id === 'string' && typeof s.name === 'string').map((s) => ({ id: s.id, name: s.name, access: String(s.access ?? ''), count: Number(s.count) || 0 })) : [];
  let saved = '';
  try {
    saved = localStorage.getItem(SPACE) || '';
  } catch {
    /* storage off */
  }
  app.set({ spaces, space: spaces.some((s) => s.id === saved) ? saved : spaces[0]?.id ?? '' });
}
