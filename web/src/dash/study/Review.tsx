import { Dialog } from '@base-ui/react/dialog';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { Btn } from '../../kit';
import { createStore, useStore } from '../../store';
import { t, tn, tr } from '../../i18n';
import { ApiError, dapi } from '../api';
import { nextReview } from '../home/dueNext';
import { keyHold } from '../layers';
import { LIVE } from '../mode';
import { dash } from '../store';

// The in-app review: the due concepts one card at a time, no chat. The server (GET /api/study/review) lists the cards, each with a
// question taken from a past ask on that concept and the answer recorded with it (else the page's first lines), all plain text;
// POST /api/study/review records one self-rating as a grade, and the server stamps every field but the concept and the rating.
// Live only: a snapshot has no app to ask, so there the button is not drawn.
export type Card = { id: string; title: string; question: string; answer: string };
type Queue = { cards: Card[]; due: number };

// the rating is the number sent (1 to 4) and the key that gives it
const RATES: [number, string][] = [[1, t('Again')], [2, t('Hard')], [3, t('Good')], [4, t('Easy')]];

/** One card: the question, then the answer and the four rates once shown. The caller keys it by card, so it starts hidden. */
function CardFace({ card, shown, failed, reveal, rate }: { card: Card; shown: boolean; failed: boolean; reveal: () => void; rate: (n: number) => void }) {
  return (
    <div className="st4-rv-card">
      <p className="t-label st4-rv-c" data-user-content>{card.title}</p>
      <p className="st4-rv-q" data-user-content>{card.question}</p>
      <div className="st4-rv-a" aria-live="polite">
        {shown && <p data-user-content={card.answer ? "" : undefined}>{card.answer || t('No saved answer for this one. Think it through, then rate it.')}</p>}
      </div>
      {shown
        ? (
          <div className="st4-rv-rates" role="group" aria-label={t('How well did you remember it?')}>
            {RATES.map(([n, word]) => (
              <button key={n} type="button" className="st4-rate" data-st4-next={n === 3 ? '' : undefined} onClick={() => rate(n)}>
                <span>{word}</span><kbd className="t-data" aria-hidden="true">{n}</kbd>
              </button>
            ))}
          </div>
        )
        : <Btn variant="primary" className="st4-rv-show" data-st4-next="" onClick={reveal}>{t('Show answer')}</Btn>}
      {failed && <p className="st4-rv-err" role="alert">{t('That did not save. Try again.')}</p>}
      <p className="t-soft st4-rv-keys">{t('Space shows the answer. Keys 1 to 4 rate it.')}</p>
    </div>
  );
}

/** Focus follows the one action that is next: Show answer, then Good, then (at the end) Done. */
function useNextFocus(at: number, shown: boolean) {
  useEffect(() => {
    const go = () => { const el = document.querySelector<HTMLElement>('.st4-rv [data-st4-next]'); if (el && document.activeElement !== el) el.focus(); };
    go();
    const id = setTimeout(go, 40); // the dialog gives focus to its popup when the button that had it goes; take it back
    // ...and when it does that later than 40 ms (a busy page): whenever the popup itself holds focus, the next action takes it
    const back = (e: FocusEvent) => { if ((e.target as HTMLElement).classList?.contains('st4-rv')) go(); };
    document.addEventListener('focusin', back);
    return () => { clearTimeout(id); document.removeEventListener('focusin', back); };
  }, [at, shown]);
}

/** The end of a run: how many were rated, when the next one is due, and Done. */
function endCard(rated: number, next: ReturnType<typeof nextReview> | null | undefined, close: () => void) {
  return (
    <div className="st4-rv-card st4-rv-end">
      <p className="st4-rv-q">{tn(rated, 'You reviewed {n} card.', 'You reviewed {n} cards.')}</p>
      {next && <p className="t-soft">{tr('Next: {title} on {day}.', { title: <span data-user-content>{next.title}</span>, day: next.when })}</p>}
      <Btn variant="primary" data-st4-next="" onClick={close}>{t('Done')}</Btn>
    </div>
  );
}

/** One run through the cards. Mounted fresh on each open, so it starts at the first card with nothing shown. */
function Session({ cards: queued, close }: { cards: Card[]; close: () => void }) {
  const [cards] = useState(queued); // the cards of this run: the queue shrinks as they are rated (and when an app grades one), which must not move the card under the reader
  const [at, setAt] = useState(0), [shown, setShown] = useState(false), [rated, setRated] = useState(0), [failed, setFailed] = useState(false);
  const busy = useRef(false), swallow = useRef(false);
  const card = cards[at], home = useStore(dash).home, next = home && nextReview(home);

  useEffect(() => {
    keyHold.set({ held: true }); // the digits rate a card here; they do not switch sections
    return () => keyHold.set({ held: false });
  }, []);
  useNextFocus(at, shown);

  const rate = async (rating: number) => {
    if (!card || !shown || busy.current) return;
    busy.current = true;
    try {
      await dapi('/api/study/review', { id: card.id, rating });
      setRated((n) => n + 1);
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) { // 404: it is no longer due (rated elsewhere): move on without counting it
        setFailed(true);
        busy.current = false;
        return;
      }
    }
    setFailed(false);
    setShown(false);
    setAt((i) => i + 1); // busy stays on until the next card is committed (the effect below): a key in that gap must not re-rate the old card
  };
  useEffect(() => { busy.current = false; }, [at]);

  const onKeyDown = (e: globalThis.KeyboardEvent) => {
    if (!card || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
    if (e.key === ' ' && !shown) {
      e.preventDefault();
      swallow.current = true; // the key's release must not press the button focus moves to
      setShown(true);
    } else if (shown && /^[1-4]$/.test(e.key)) {
      e.preventDefault();
      void rate(+e.key);
    }
  };
  const onKeyUp = (e: globalThis.KeyboardEvent) => {
    if (e.key !== ' ' || !swallow.current) return;
    swallow.current = false;
    e.preventDefault();
  };
  // on the document, not the card: while the dialog gives focus to its popup the keys must still reach the card.
  // One listener for the screen's life; it calls the handlers of the latest render (set before paint), so a key right after a card swap is never lost to a re-bind.
  const keys = useRef({ onKeyDown, onKeyUp });
  useLayoutEffect(() => { keys.current = { onKeyDown, onKeyUp }; });
  useEffect(() => {
    const down = (e: globalThis.KeyboardEvent) => keys.current.onKeyDown(e), up = (e: globalThis.KeyboardEvent) => keys.current.onKeyUp(e);
    document.addEventListener('keydown', down);
    document.addEventListener('keyup', up);
    return () => {
      document.removeEventListener('keydown', down);
      document.removeEventListener('keyup', up);
    };
  }, []);

  return (
    <div className="st4-rv-in">
      <div className="st4-rv-top">
        <Dialog.Title render={<h2 />} className="t-label st4-rv-t">{t('Review')}</Dialog.Title>
        {card && <span className="t-data st4-rv-n">{t('Card {i} of {n}', { i: at + 1, n: cards.length })}</span>}
        <Dialog.Close className="st4-rv-x" aria-label={t('Close review')}><X size={20} aria-hidden="true" /></Dialog.Close>
      </div>
      <span className="st4-rv-bar" aria-hidden="true"><i style={{ transform: `scaleX(${at / cards.length})` }} /></span>
      {card
        ? (
          <CardFace key={card.id} card={card} shown={shown} failed={failed} reveal={() => setShown(true)} rate={(n) => void rate(n)} />
        )
        : (
          endCard(rated, next, close)
        )}
    </div>
  );
}

// One list for the whole page: the Study button and Home's Start review read it, so a review done on one is gone from the other.
const due = createStore<Queue>({ cards: [], due: 0 });
let asked = false;
const load = () => (LIVE ? dapi<Queue>('/api/study/review').then((q) => due.set(q), () => {}) : Promise.resolve());

/** The due cards: GET /api/study/review (live only; a snapshot has no app to ask, so the list stays empty), asked once when the first part mounts. `load` asks again, and the promise ends when the list is in. */
export function useReviewQueue() {
  useEffect(() => { if (!asked) { asked = true; void load(); } }, []);
  return { queue: useStore(due), load };
}

/** The review itself, in a dialog over whatever page opened it. `onClose` runs on every way out (Done, the X, Esc); `finalFocus` says where focus goes then. */
export function ReviewDialog({ open, cards, onClose, finalFocus }: { open: boolean; cards: Card[]; onClose: () => void; finalFocus?: () => HTMLElement | null }) {
  return (
    <Dialog.Root open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="scrim st4-rv-scrim" />
        <Dialog.Popup className="st4-rv" aria-modal="true" initialFocus={() => document.querySelector<HTMLElement>('.st4-rv [data-st4-next]')} finalFocus={finalFocus}>
          <Session cards={cards} close={onClose} />
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

