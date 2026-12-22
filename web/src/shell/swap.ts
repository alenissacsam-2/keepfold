import { flushSync } from 'react-dom';

// The sidebar's fold runs inside a view transition, so the browser morphs the rail and the dock to their new size and cross-fades the page
// while the work stays off the main thread (shell.css, "the fold"). Nothing animates when a key did it (html[data-input="key"], input.ts),
// when the page is hidden, or when the browser has no API: the state just changes.
type Doc = Document & { startViewTransition?: (update: () => void) => { finished: Promise<void> } };

const html = document.documentElement;

/** Run `update` (it changes React state) inside the fold's view transition; without one, just run it. */
export function foldView(update: () => void): void {
  const doc = document as Doc;
  if (!doc.startViewTransition || html.dataset.input === 'key' || document.hidden) return update();
  html.dataset.vt = 'fold';
  const done = () => { delete html.dataset.vt; };
  // flushSync: the new picture is taken as soon as the callback returns, so React must have drawn it by then
  doc.startViewTransition(() => flushSync(update)).finished.then(done, done);
}
