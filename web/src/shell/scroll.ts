// Scroll memory: going back to a place restores where the page was; a new place starts at its top. "Back" is the browser's Back, a
// fragment link, or a BackLink (`markBack`); a click on the sidebar is never one. The page scroller is the window (the Brain's List
// keeps its own scroll in its stage).
history.scrollRestoration = 'manual';
const saved = new Map<string, number>();
let back = false;
addEventListener('popstate', () => { back = true; });

/** The next `arrive` is a way back. */
export const markBack = () => { back = true; };

/** Call before the page changes: remember where `id` was scrolled to. */
export const leave = (id: string | null) => { if (id) saved.set(id, window.scrollY); };

// The place each group's router shows now. A crossing between the app and the dashboard is seen only by the router of the
// group it enters, so that router saves the other group's place (L44: Back across groups came back at the top).
const placeOf: Record<string, () => string | null> = {};
/** A router names the place it shows now. */
export const own = (group: string, place: () => string | null) => { placeOf[group] = place; };
/** Before a crossing out of `group`: remember where its place was scrolled to. */
export const leaveGroup = (group: string) => leave(placeOf[group]?.() ?? null);

/** Call once the new place is drawn: its saved position on a way back, else the top. */
export function arrive(id: string | null) {
  const y = back && id ? saved.get(id) ?? 0 : 0;
  back = false;
  delete document.documentElement.dataset.toasted; // the toasts' room (shell.css) ends with the place it was kept for
  const go = () => window.scrollTo({ top: y, behavior: 'instant' });
  if (y) requestAnimationFrame(go); // the place is drawn by then, so the page is tall enough
  else go();
}
