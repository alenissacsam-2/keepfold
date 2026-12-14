import { announceLater } from '../../feedback';
import { createStore } from '../../store';
import { t } from '../../i18n';
import { route } from '../route';

// The reader's one door. `open(id, opener)` shows a page; `close()` puts focus back on the opener, or on the tab's h1 when
// the opener is gone. `via: 'inspector'` hides the brain inspector while the reader is up (one right-hand sheet at a time).
// A page opened from inside the reader (a wikilink, a chip) keeps the first opener: the focus return is to where the
// reader began, not to a link that is not there any more.
export const rd = createStore({ id: null as string | null, via: null as 'inspector' | null });
let opener: HTMLElement | null = null;

const home = () => document.getElementById('reader');
const inside = (e: Element | null) => !!e && !!home()?.contains(e);
const live = (e: Element | null): e is HTMLElement => e instanceof HTMLElement && e.isConnected && e !== document.body && !e.closest('[hidden]');

/** Put focus where the reader began, else on the h1 of the section; only when focus would otherwise be lost. */
function restore(to: HTMLElement | null) {
  const f = () => {
    const a = document.activeElement;
    if (a && a !== document.body && a.isConnected && !inside(a)) return; // the user already went elsewhere
    const h1 = document.querySelector<HTMLElement>(`#view-${route.get().current} h1`);
    (live(to) ? to : h1)?.focus({ preventScroll: live(to) });
  };
  // after React has drawn the close (the inspector it hid is back); a microtask when that is done, else the next task
  queueMicrotask(() => (live(to) || !to ? f() : setTimeout(f, 0)));
}

export const readerBus = {
  open(id: string, from?: Element | null, via?: 'inspector'): void {
    const s = rd.get(), a = from ?? document.activeElement;
    if (s.id != null && inside(a) ) {
      rd.set({ id }); // from inside the reader: the first opener and the first door stay
      return;
    }
    opener = live(a) ? a : null;
    rd.set({ id, via: via ?? null });
  },
  close(): void {
    const s = rd.get();
    if (s.id == null) return;
    const a = document.activeElement, lost = !a || a === document.body || inside(a), to = opener;
    opener = null;
    rd.set({ id: null, via: null });
    if (lost) restore(to);
  },
  /** The page left the store (removed, or private and the server relocked): gone at once, said once. */
  gone(): void {
    if (rd.get().id == null) return;
    readerBus.close();
    announceLater(t('That page is no longer shown.'));
  },
};
