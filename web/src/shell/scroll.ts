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

/** Call once the new place is drawn: its saved position on a way back, else the top. */
export function arrive(id: string | null) {
  const y = back && id ? saved.get(id) ?? 0 : 0;
  back = false;
  const go = () => window.scrollTo({ top: y, behavior: 'instant' });
  if (y) requestAnimationFrame(go); // the place is drawn by then, so the page is tall enough
  else go();
}
