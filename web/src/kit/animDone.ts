/** Run `done` once when an element's CSS animation ends or is cancelled (display:none, unmount of a sibling, an interrupted animation fire `animationcancel`, never `animationend`). Returns the cleanup that removes both listeners. */
export function onAnimationDone(el: EventTarget, done: () => void): () => void {
  const off = () => { el.removeEventListener('animationend', handle); el.removeEventListener('animationcancel', handle); };
  const handle = () => { off(); done(); };
  el.addEventListener('animationend', handle);
  el.addEventListener('animationcancel', handle);
  return off;
}
