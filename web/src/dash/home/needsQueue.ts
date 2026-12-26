// Needs you on Home: the order of the questions. Pure (no DOM, no words), so a unit test runs it in Node.

/** The call a button makes (the same calls Needs you makes), and the toast it says. */
export type Answer = { path: string; body: object; said: string };
/** `change`: what a Yes does (the line Needs you shows under a card); `yesText` and `noText`: the buttons' words when they are not Yes, right and Not right. */
export type Need = { id: string; kind: string; text: string; yes: Answer; no: Answer; change?: string; yesText?: string; noText?: string };

/** At most this many questions are asked on Home; the rest wait in Needs you. */
export const SHOWN = 3;

/** The questions in the order they are asked: a question put off with Later goes behind the others, the first one put off first. */
export function inOrder(needs: Need[], later: string[]): Need[] {
  const rank = (n: Need) => later.indexOf(n.id); // -1 for a question not put off: those stay first, in their own order
  return needs.map((n, i) => ({ n, i })).sort((a, b) => rank(a.n) - rank(b.n) || a.i - b.i).map((x) => x.n);
}

/** Later on `id`: it goes to the back (and, put off again, behind the ones put off after it). */
export const snooze = (later: string[], id: string): string[] => [...later.filter((x) => x !== id), id];

/** How many lines wait in Needs you: the view's count, less the questions answered since the view was drawn. */
export function waitingCount(view: { count?: number; today?: { type: string; key: string }[] } | null, queued: number, answered: ReadonlySet<string>): number {
  const today = new Set((view?.today || []).map((c) => `${c.type}:${c.key}`));
  const gone = [...answered].filter((id) => today.has(id)).length;
  return Math.max(0, Number(view?.count ?? queued + gone) - gone);
}
