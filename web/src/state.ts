import { createStore } from './store';

export type EgressRow = { on?: boolean | null; loopback?: boolean; module?: string; dest?: string; what?: string; when?: string; switch?: string; last_run?: string | null };
export type Egress = { rows?: EgressRow[]; apps?: number };

// Page-wide state: the banner text once the app is gone, the edition (Business shows only for
// business), the Needs you count, the Local badge's answer.
export const app = createStore({
  gone: '',
  edition: 'student',
  review: 0,
  egress: null as Egress | null,
});

// What the Business screen did last (R10 sets it; Status's Edition card says it).
export const biz = createStore({ choice: null as string | null });

// [id, name, what] as app.js's EDITIONS (Status's Edition card, About you's picker).
export const EDITIONS: [string, string, string][] = [
  ['student', 'Studying', 'Exams, courses and placements: reviews, tests and your next question.'],
  ['personal', 'My own life and work', 'One memory for every AI app: today, open loops, people, chats and your journal.'],
  ['business', 'My team or company', 'Everything in Personal, plus a team server your firm’s AI apps share.'],
];
