import { flushSync } from 'react-dom';
import type { Root } from 'react-dom/client';
import type { ReactNode } from 'react';
import { beginLaunch } from './launch';

// A page opened from another one (Home, Brain, Chat are two documents, joined by a cross-document view transition) should be
// the finished page in its first picture. Drawn at once, the window passed through three half-made pictures on the way (the
// static shell, the head with an empty column, "Loading your notes") while the data was still on its way, and each showed as
// a flash. So the entry scripts (render-blocking, main.tsx and dash.tsx) wait here for the page's first data, then draw in one
// go: the old page stays on screen meanwhile, and the transition fades into the finished one. A slow or failed answer does not
// hold the page: after CAP ms it is drawn as it is, and the screens' own loading shapes take over.
const CAP = 700;

/** Wait for `first` (a promise that never rejects, or is skipped on failure) for at most CAP ms, then draw `page` before the first paint. */
export async function drawWhenReady(root: Root, page: ReactNode, first: Promise<unknown>[]): Promise<void> {
  if (first.length) {
    let timer = 0;
    const cap = new Promise((done) => { timer = window.setTimeout(done, CAP); });
    await Promise.race([Promise.all(first.map((p) => p.catch(() => undefined))), cap]);
    clearTimeout(timer);
  }
  beginLaunch(); // the cold launch plays from the page's first picture (launch.ts)
  flushSync(() => root.render(page));
}

/* ---- the cross-document view transition (T4): Home, Brain and Study are one document, Chat and the settings another, joined by `@view-transition`
   (shell/tokens.css). A key press changes the page with no fade (the same rule as swap.ts), and an aborted transition (the next page arrived
   late, or the user went on) rejects its `ready` and `finished` promises: caught here, so the console stays clean. ---- */
type Vt = { skipTransition(): void; ready: Promise<void>; finished: Promise<void> };
type VtEvent = Event & { viewTransition?: Vt | null };
const keyed = () => document.documentElement.dataset.input === 'key';
addEventListener('pageswap', (e) => { const vt = (e as VtEvent).viewTransition; if (vt && keyed()) vt.skipTransition(); });
addEventListener('pagereveal', (e) => {
  const vt = (e as VtEvent).viewTransition;
  if (!vt) return;
  vt.ready.catch(() => undefined);
  vt.finished.catch(() => undefined);
  if (keyed()) vt.skipTransition();
});
