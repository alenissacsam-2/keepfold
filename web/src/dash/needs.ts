import { createStore } from '../store';

/** How many lines wait in Needs you. The sidebar badge reads it; the page that loads the queue (Home) sets it. */
export const needs = createStore({ n: 0 });
/** True once Home's Needs card has had its first answer (a queue, or an error): Home holds its first draw for it, so the card never arrives under tiles already drawn. */
export const needsAnswered = createStore({ done: false });
