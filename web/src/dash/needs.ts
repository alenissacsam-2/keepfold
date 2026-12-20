import { createStore } from '../store';

/** How many lines wait in Needs you. The sidebar badge reads it; the page that loads the queue (Home) sets it. */
export const needs = createStore({ n: 0 });
