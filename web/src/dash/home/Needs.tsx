import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Btn, Tile } from '../../kit';
import { toast } from '../../feedback';
import { t } from '../../i18n';
import { canMove } from '../../motion';
import { dapi } from '../api';
import { needs, needsAnswered } from '../needs';
import { snooze, type Answer, type Need } from './needsQueue';
import { needsQueue } from './needsView';

// Needs you, one question at a time, from the same view the Needs you page reads (GET /api/review), answered through the same calls.
// Answering slides the next question in (home.css); when none is left the card fades away and its row folds shut. Live only: the snapshot has no app to ask.
const errText = (e: unknown) => (e as Error).message || t('The app is not answering.');
// Closing: the card fades (FADE_MS), then its row folds shut (FOLD_MS, the grid-row transition in home.css) and the page under it moves up with it. A key or
// reduced motion: the fade alone, then the row is gone.
const FADE_MS = 120, FOLD_MS = 220;
const closeMs = () => FADE_MS + (canMove() ? FOLD_MS : 0);

export default function Needs() {
  const [view, setView] = useState<unknown>(null);
  const [later, setLater] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [closing, setClosing] = useState(false);
  const [slid, setSlid] = useState(false); // after the first answer, a new question slides in (on first load it is simply there)
  const question = useRef<HTMLDivElement>(null);
  const acted = useRef(false); // a button was pressed: focus follows the question, and the next one slides in
  const last = useRef<Need | null>(null);

  const load = useCallback(() => dapi('/api/review').then(setView, () => {}).finally(() => needsAnswered.set({ done: true })), []);
  useEffect(() => {
    void load();
    const show = () => { if (!document.hidden) void load(); };
    document.addEventListener('visibilitychange', show);
    return () => document.removeEventListener('visibilitychange', show);
  }, [load]);

  const queue = needsQueue(view, later), now = queue[0];
  if (now) last.current = now;
  const waiting = Number((view as { count?: number } | null)?.count ?? queue.length);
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

  async function answer(a: Answer) {
    if (busy) return;
    setBusy(true);
    acted.current = true;
    setSlid(true);
    try {
      const r = await dapi(a.path, a.body);
      toast.ok(a.said);
      if (r && Array.isArray(r.today)) setView(r); else await load();
    } catch (e) {
      acted.current = false;
      toast.error(errText(e));
    }
    setBusy(false);
  }

  const shown = now ?? (closing ? last.current : null);
  const snoozeNow = () => { if (!shown) return; acted.current = true; setSlid(true); setLater((l) => snooze(l, shown.id)); };
  // Y, N and S answer the question on show, but only while focus is inside this card (WCAG 2.1.4: a single-letter key must not act page-wide), and not when
  // the key is typed into a field or goes with a modifier. The handler is rebuilt every render, so it sees the question and `busy` of this render.
  const onKey = (e: KeyboardEvent<HTMLElement>) => {
    if (!now || e.ctrlKey || e.metaKey || e.altKey || (e.target as HTMLElement).closest('input, textarea, select, [contenteditable]')) return;
    const k = e.key.toLowerCase();
    if (k === 'y') void answer(now.yes);
    else if (k === 'n') void answer(now.no);
    else if (k === 's' && queue.length > 1) snoozeNow();
    else return;
    e.preventDefault();
  };
  if (!shown) return null;
  return (
    <div className="hm-needs-fold" data-closing={!now || undefined} inert={!now}>
      <div className="hm-needs-in">
        <Tile as="section" className="hm-needs" aria-labelledby="needs-h" onKeyDown={onKey}>
          <h2 id="needs-h" className="t-title hm-needs-h">{t('Needs you · {at} of {of}', { at: '1', of: String(Math.max(queue.length, 1)) })}</h2>
          <div key={shown.id} className="hm-need" data-slid={slid || undefined}>
            <div ref={question} tabIndex={-1} className="hm-q">
              <p className="hm-qtext" data-user-content>{shown.text}</p>
              {/* one meta line: a guess says so (that is what "waiting for approval" meant); any other question says what kind it is */}
              <p className="t-label hm-qkind">{shown.id.startsWith('pending:') ? t('Keepfold’s guess. You have not confirmed it.') : shown.kind}</p>
            </div>
            <div className="hm-acts">
              {queue.length > 1 && <Btn variant="ghost" sm className="hm-later" aria-keyshortcuts="S" onClick={snoozeNow}>{t('Later')} <kbd className="hm-kbd" aria-hidden="true">S</kbd></Btn>}
              <Btn variant="ghost" sm className="hm-no" data-sound="skip" aria-keyshortcuts="N" aria-busy={busy || undefined} onClick={() => void answer(shown.no)}>{t('Not right')} <kbd className="hm-kbd" aria-hidden="true">N</kbd></Btn>
              <Btn variant="secondary" sm className="hm-yes" data-sound="keep" aria-keyshortcuts="Y" aria-busy={busy || undefined} onClick={() => void answer(shown.yes)}>{t('Yes, right')} <kbd className="hm-kbd" aria-hidden="true">Y</kbd></Btn>
            </div>
          </div>
        </Tile>
      </div>
    </div>
  );
}
