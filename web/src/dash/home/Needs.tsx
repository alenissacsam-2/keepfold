import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { answerQueue } from '../../answerQueue';
import { Btn, Tile } from '../../kit';
import { toast, undoable } from '../../feedback';
import { t } from '../../i18n';
import { canMove } from '../../motion';
import { createStore, useStore } from '../../store';
import { dapi } from '../api';
import { needs, needsAnswered } from '../needs';
import { snooze, waitingCount, type Answer, type Need } from './needsQueue';
import { needsQueue } from './needsView';

// Needs you, one question at a time, from the same view the Needs you page reads (GET /api/review), answered through the same calls.
// Answering slides the next question in (home.css); when none is left the card fades away and its row folds shut. Live only: the snapshot has no app to ask.
const errText = (e: unknown) => (e as Error).message || t('The app is not answering.');
// Closing: the card fades (FADE_MS), then its row folds shut (FOLD_MS, the grid-row transition in home.css) and the page under it moves up with it. A key or
// reduced motion: the fade alone, then the row is gone.
const FADE_MS = 120, FOLD_MS = 220;
const closeMs = () => FADE_MS + (canMove() ? FOLD_MS : 0);

// An answer never makes the next question wait: the question goes at once and its POST joins the serial queue Needs you uses (answerQueue.ts).
// The list is asked again after the last one; a failed answer brings its question back, with the app's words in a toast.
const drawn = createStore({ v: 0 }); // Home draws again when the answered questions change
const saving = createStore({ on: false }); // an answer's POST is in flight: the tile's edge shows it (kit.css)
const redraw = () => drawn.set({ v: drawn.get().v + 1 });
type Cx = { commit: (view: unknown) => void };
const answers = answerQueue<Cx>({
  ...undoable,
  post: (path, body) => dapi(path, body).catch((e) => { toast.error(errText(e)); return null; }),
  view: () => dapi('/api/review'),
  saved: t('{n} answers saved.'),
  ok: toast.ok,
  show(cx, view, release) { cx.commit(view); release(); redraw(); },
  saving: (on) => saving.set({ on }),
  restored: redraw,
  drawn: redraw,
});

// Later lasts for the window's session: a reload keeps the order (the owner put these questions off on purpose)
const LATER = 'keepfold.needs.later';
const savedLater = (): string[] => {
  try { const v = JSON.parse(sessionStorage.getItem(LATER) || '[]'); return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : []; } catch { return []; }
};
const keepLater = (l: string[]) => { try { sessionStorage.setItem(LATER, JSON.stringify(l)); } catch { /* storage off: Later lasts until the reload */ } };

// The lines under the question. One meta line: a guess says so (that is what "waiting for approval" meant); any other question says what kind it is.
// Then what a Yes does (the page shows it too), and how many more wait in Needs you: Home asks at most SHOWN, so this card, the sidebar and the page add up to one number.
function Notes({ need, more }: { need: Need; more: number }) {
  return (
    <>
      <p className="t-label hm-qkind">{need.id.startsWith('pending:') ? t('Keepfold’s guess. You have not confirmed it.') : need.kind}</p>
      {need.change && <p className="t-label hm-qkind hm-qchange">{need.change}</p>}
      {more > 0 && <p className="t-label hm-qkind hm-qmore">{t('{n} more in Needs you.', { n: more })}</p>}
    </>
  );
}

export default function Needs() {
  const [view, setView] = useState<unknown>(null);
  const [later, setLater] = useState<string[]>(savedLater);
  const [closing, setClosing] = useState(false);
  const [slid, setSlid] = useState(false); // after the first answer, a new question slides in (on first load it is simply there)
  const question = useRef<HTMLDivElement>(null);
  const acted = useRef(false); // a button was pressed: focus follows the question, and the next one slides in
  const last = useRef<Need | null>(null);

  useStore(drawn);
  const saves = useStore(saving).on;
  const load = useCallback(() => dapi('/api/review').then(setView, () => {}).finally(() => needsAnswered.set({ done: true })), []);
  useEffect(() => {
    void load();
    const show = () => { if (!document.hidden) void load(); };
    document.addEventListener('visibilitychange', show);
    return () => document.removeEventListener('visibilitychange', show);
  }, [load]);

  const queue = needsQueue(view, later, answers.answered), now = queue[0];
  if (now) last.current = now;
  const waiting = waitingCount(view as Parameters<typeof waitingCount>[0], queue.length, answers.answered); // the same number the Needs you page and the sidebar show
  useEffect(() => { needs.set({ n: waiting }); }, [waiting]); // the sidebar's badge and the page's lead

  // the pressed button is gone: focus goes to the next question, or to the page title when none is left
  useEffect(() => {
    if (!acted.current) return;
    acted.current = false;
    (now ? question.current : document.getElementById('h-home'))?.focus({ preventScroll: true });
  }, [now?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (now || !view || !last.current) return;
    setClosing(true);
    const id = window.setTimeout(() => { setClosing(false); last.current = null; }, closeMs());
    return () => window.clearTimeout(id);
  }, [now, view]);

  function answer(id: string, a: Answer) {
    if (answers.answered.has(id)) return; // a second press before the page drew again
    acted.current = true;
    setSlid(true);
    answers.enqueue({ cx: { commit: setView }, ids: [id], path: a.path, body: a.body, said: a.said, hold: true }, true);
  }

  const shown = now ?? (closing ? last.current : null);
  const snoozeNow = () => { if (!shown) return; acted.current = true; setSlid(true); setLater((l) => { const next = snooze(l, shown.id); keepLater(next); return next; }); };
  // Y, N and S answer the question on show, but only while focus is inside this card (WCAG 2.1.4: a single-letter key must not act page-wide), and not when
  // the key is typed into a field or goes with a modifier. The handler is rebuilt every render, so it sees the question of this render.
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (!now || e.ctrlKey || e.metaKey || e.altKey || (e.target as HTMLElement).closest('input, textarea, select, [contenteditable]')) return;
    const k = e.key.toLowerCase();
    if (k === 'y') answer(now.id, now.yes);
    else if (k === 'n') answer(now.id, now.no);
    else if (k === 's' && queue.length > 1) snoozeNow();
    else return;
    e.preventDefault();
  };
  if (!shown) return null;
  return (
    <div className="hm-needs-fold" data-closing={!now || undefined} inert={!now}>
      <div className="hm-needs-in">
        <Tile as="section" className="hm-needs" aria-labelledby="needs-h" saving={saves} onKeyDown={onKey}>
          <h2 id="needs-h" className="t-title hm-needs-h">{waiting > 0 ? t('Needs you · {at} of {of}', { at: '1', of: String(Math.min(queue.length, waiting)) }) : t('Needs you')}</h2>
          <div key={shown.id} className="hm-need" data-slid={slid || undefined}>
            <div ref={question} tabIndex={-1} className="hm-q">
              <p className="hm-qtext" data-user-content>{shown.text}</p>
              <Notes need={shown} more={waiting - queue.length} />
            </div>
            <div className="hm-acts">
              {/* the page's order: yes, no, later */}
              <Btn variant="secondary" sm className="hm-yes" data-sound="keep" aria-keyshortcuts="Y" onClick={() => answer(shown.id, shown.yes)}>{shown.yesText ?? t('Yes, right')} <kbd className="hm-kbd" aria-hidden="true">Y</kbd></Btn>
              <Btn variant="ghost" sm className="hm-no" data-sound="skip" aria-keyshortcuts="N" onClick={() => answer(shown.id, shown.no)}>{shown.noText ?? t('Not right')} <kbd className="hm-kbd" aria-hidden="true">N</kbd></Btn>
              {queue.length > 1 && <Btn variant="ghost" sm className="hm-later" aria-keyshortcuts="S" onClick={snoozeNow}>{t('Later')} <kbd className="hm-kbd" aria-hidden="true">S</kbd></Btn>}
            </div>
          </div>
        </Tile>
      </div>
    </div>
  );
}
