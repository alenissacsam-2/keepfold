import { reduced } from '../hooks';

/** The spring of a pill that glides, a lens, a layout change (the premium pass's `lens`). Keep one copy: motion.ts (pmotion) may own it later. */
export const LENS = { type: 'spring', visualDuration: 0.3, bounce: 0.1 } as const;

/** The last input was a key (html[data-input], input.ts): a key action never animates. */
export const byKey = () => document.documentElement.dataset.input === 'key';

/** True when a move should not animate: a key, or motion is reduced (a fade may still play). */
export const still = () => reduced() || byKey();
