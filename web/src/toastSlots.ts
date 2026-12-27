// The toast slots' eviction rules (feedback.tsx), kept pure so a node test can run them.
// A toast is sticky when it is an error, has an action (Undo), or never times out (a progress toast). A sticky toast is
// never evicted by an info toast; an info toast waits in a free slot, or is only said aloud when both slots are sticky.

export type Shown = { id: string; sticky: boolean };
export const SLOTS = 2;

export const isSticky = (kind: 'error' | 'ok' | undefined, hasAction: boolean, timeout: number) =>
  kind === 'error' || hasAction || timeout === 0;

/** The shown toasts a new toast takes the place of. `null`: no slot for it, so it is only said aloud. */
export function evictFor(shown: Shown[], sticky: boolean): Shown[] | null {
  const evictable = shown.filter((s) => !s.sticky);
  if (!sticky && shown.length >= SLOTS && !evictable.length) return null;
  // a sticky toast replaces the info one, else the oldest sticky one
  return sticky && !evictable.length && shown.length >= SLOTS ? shown.slice(0, 1) : evictable;
}
