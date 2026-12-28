import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Calendar, Check, Copy, Play } from 'lucide-react';
import { Bars, Btn, Roll, State } from '../../kit';
import { toast } from '../../feedback';
import { t, tn, tr } from '../../i18n';
import { dapi } from '../api';
import { copyText } from '../copy';
import { readerBus } from '../reader/bus';
import { show } from '../route';
import { pollNow } from '../store';
import { ReviewDialog, useReviewQueue } from '../study/Review';
import { MLi, MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { dueWeek, minutesFor, type DueRow } from './glance';
import { nextReview, nextTest, testWhen } from './dueNext';
import { STATE_SHAPE, STATE_WORD, whyText } from './model';
import { KIND_WORDS, dayLetter, dayLong } from './words';
import './due.css';

const SHOWN = 3;

// What a row says under its title: a plan item its state and the planner's reason ("Needs refresh, Due for review"), a dated one what it is and when ("Test, due today").
// The planner's own lines may join facts with a middle dot; commas read better.
function rowLine(r: DueRow): string {
  const taught = r.kind === 'plan' && r.why ? /^Taught(?: (today|yesterday|(\d+) days ago))?, not yet checked$/.exec(r.why) : null;
  if (taught) { // a concept taught and not checked yet: one short line, what is missing first ("Not checked yet. Taught yesterday.")
    const when = !taught[1] ? '' : taught[1] === 'today' ? t('Taught today.') : taught[1] === 'yesterday' ? t('Taught yesterday.') : t('Taught {n} days ago.', { n: taught[2] });
    return [t('Not checked yet.'), when].filter(Boolean).join(' ');
  }
  if (r.kind === 'plan') return [r.state && STATE_WORD[r.state], r.why && whyText(r.why)].filter(Boolean).join(', ').replaceAll(' · ', ', ');
  const what = r.kind === 'test' ? t('Test') : r.kind === 'loop' ? KIND_WORDS.loop : KIND_WORDS.decision;
  return t('{kind}, {when}', { kind: what, when: r.late ? t('Overdue') : t('Due today') });
}

/** One thing to do next: a 44 px button that opens the page in the reader (a plain row when the page is not in the brain). The title is the note's own text, so it stays untrusted. */
function Row({ r, open }: { r: DueRow; open: boolean }) {
  const shape = STATE_SHAPE[r.state ?? ''] ?? 'off';
  const glyph = r.kind === 'plan' ? <State s={shape} word="" /> : <span className="k-state"><Calendar size={14} aria-hidden="true" /></span>;
  const body = <>{glyph}<span><span className="hm-dr-t" data-user-content>{r.title}</span><span className="hm-dr-s">{rowLine(r)}</span></span></>;
  return open
    ? <button type="button" className="hm-dr" onClick={(e) => readerBus.open(r.id, e.currentTarget)}>{body}</button>
    : <div className="hm-dr">{body}</div>;
}

/** Put the review command on the clipboard, for an AI app to run. */
async function copyReview() {
  if (await copyText('/keepfold review')) toast.ok(t('Copied /keepfold review. Paste it into Claude or another AI app to start.'));
  else toast.error(t('Could not copy. Type /keepfold review in your AI app.'));
}

/** The morning prompt for an AI app: today's plan, a 90-second card, the confirmed profile. */
async function copyPrep() {
  try {
    const { text } = await dapi('/api/study/prep');
    if (await copyText(text)) toast.ok(t('Copied your prep prompt. Paste it into Claude or another AI app.'));
    else toast.error(t('Could not copy. Try again.'));
  } catch (e) {
    toast.error((e as Error).message);
  }
}

/** The line under Start review: how many cards run here, and how many other things are due. */
function dueCaption(cards: number, other: number): ReactNode {
  if (cards <= 0) return t('Copies /keepfold review');
  const first = tn(cards, '{n} card, about {min} min', '{n} cards, about {min} min', { min: minutesFor(cards, 0) });
  return other > 0 ? `${first}. ${tn(other, '{n} other thing is due.', '{n} other things are due.')}` : first;
}

/** Done for today: what was reviewed and when the next one is. */
function doneLines(reviewed: number, next: ReactNode) {
  return (
    <>
      <p className="hm-due-done" tabIndex={-1} data-after><Check size={18} aria-hidden="true" />{t('Done for today')}</p>
      <p className="hm-due-line">{tn(reviewed, 'You reviewed {n} card.', 'You reviewed {n} cards.')}</p>
      {next && <p className="hm-due-line">{next}</p>}
    </>
  );
}

/** Nothing due and nothing reviewed: only what is worth saying. */
function idleLines(quiet: boolean, next: ReactNode) {
  return (
    <>
      {quiet && <p className="hm-due-done" tabIndex={-1} data-after>{t('Nothing due.')}</p>}
      {next && <p className="hm-due-line hm-due-first" tabIndex={-1} data-after>{next}</p>}
    </>
  );
}

// Due today. Three states, each a fact about today and never a streak: `due` (a count, the one filled button, its caption, the rows), `done` (something was reviewed today and nothing is
// left) and `idle` (nothing is due and nothing was reviewed). Live, the button runs the review here (the dialog of the Study page); in a snapshot, or with no card to ask, it copies the command.
export default function Due() {
  const { home, byId, studies, live, openable } = useCtx();
  const arrive = useArrive(), row = useArrive(true);
  const d = useMemo(() => dueWeek(home, byId), [home, byId]);
  const { queue, load } = useReviewQueue();
  const [open, setOpen] = useState(false);
  const closed = useRef(0); // when the review last closed: focus has to land somewhere if the button went with the last card
  const top = Math.max(1, ...d.days.map((x) => x.n));
  const cards = live ? queue.cards.length : 0, inApp = cards > 0;
  const reviewed = Number(home.reviewed_today) || 0;
  const mode = d.count > 0 ? 'due' : reviewed > 0 && !inApp ? 'done' : 'idle';
  const test = nextTest(home), next = nextReview(home);

  const copy = copyReview, prep = copyPrep;
  const close = () => {
    setOpen(false);
    closed.current = Date.now();
    void Promise.all([load(), pollNow()]); // the count rolls down to what is left
  };
  const first = useRef(true);
  useEffect(() => { // the plan or today's count moved (an AI app graded something): the cards left may have too
    if (first.current) first.current = false;
    else void load();
  }, [d.count, reviewed, load]);
  useEffect(() => {
    if (mode === 'due' || Date.now() - closed.current > 3000) return;
    closed.current = 0;
    document.querySelector<HTMLElement>('.hm-due [data-after]')?.focus();
  }, [mode]);

  const other = d.count - cards;
  const caption = dueCaption(cards, other);
  const testText = test && tr('{title}, {when}', { title: <span data-user-content>{test.title}</span>, when: testWhen(test.left) });
  const quiet = mode === 'idle' && !next && !test; // nothing at all to say but that: the lead line says it too, so it is said here only when the tile would be bare
  const next_ = next && (mode === 'done' ? tr('Next: {title} on {day}.', { title: <span data-user-content>{next.title}</span>, day: next.when }) : t('Next review on {day}.', { day: next.when }));

  return (
    <MTile as="section" className="hm-due" aria-labelledby="due-h" data-state={mode} {...arrive}>
      <h2 id="due-h" className="t-label" {...(mode === 'idle' && !next && !quiet ? { tabIndex: -1, 'data-after': '' } : {})}>{t('Due today')}</h2>
      {mode === 'due' && (
        <>
          <p className="t-display hm-big" data-count={d.count}><Roll value={d.count} /></p>
          {d.reviews > 0 && (
            <>
              <Btn variant="primary" size="lg" className="hm-wide hm-start" data-sound="keep" aria-describedby="due-cap" onClick={() => (inApp ? setOpen(true) : void copy())}>
                {inApp ? <Play size={16} aria-hidden="true" /> : <Copy size={16} aria-hidden="true" />}{t('Start review')}
              </Btn>
              <p id="due-cap" className="k-cap">{caption}</p>
              {inApp && <Btn variant="ghost" sm className="hm-copy" onClick={() => void copy()}>{t('Copy for Claude')}</Btn>}
            </>
          )}
          <p className="t-label hm-wkh" aria-hidden="true">{t('Due this week')}</p>
          <Bars values={d.days.map((x) => (x.n ? 24 + (76 * x.n) / top : 0))} lit={d.todayAt} labels={d.days.map((x) => dayLetter(x.day))} counts={d.days.map((x) => x.n)}
            label={t('Due this week: {days}', { days: d.days.map((x) => `${dayLong(x.day)} ${x.n}`).join(', ') })} />
          <p id="due-up" className="t-label hm-up">{t('Up next')}</p>
          <ul className="hm-due-rows" aria-labelledby="due-up">
            {d.rows.slice(0, SHOWN).map((r, i) => <MLi key={r.id + i} {...row}><Row r={r} open={openable(r.id)} /></MLi>)}
            {d.rows.length > SHOWN && (
              <li className="hm-all"><Btn variant="ghost" sm onClick={() => show(studies ? 'study' : 'brain')}>{t('See all {n}', { n: d.rows.length })}</Btn></li>
            )}
          </ul>
        </>
      )}
      {mode === 'done' && doneLines(reviewed, next_)}
      {mode === 'idle' && idleLines(quiet, next_)}
      {live && <Btn variant="ghost" sm className="hm-copy" onClick={() => void prep()}>{t('Copy prep prompt')}</Btn>}
      {test && (
        <div className="hm-due-foot">
          <p id="next-test-h" className="t-label">{t('Next test')}</p>
          {openable(test.id)
            ? <button type="button" className="hm-dr" aria-describedby="next-test-h" onClick={(e) => readerBus.open(test.id, e.currentTarget)}><span className="hm-dr-t">{testText}</span></button>
            : <div className="hm-dr"><span className="hm-dr-t">{testText}</span></div>}
        </div>
      )}
      {live && <ReviewDialog open={open} cards={queue.cards} onClose={close} finalFocus={() => document.querySelector<HTMLElement>('.hm-due .hm-start, .hm-due [data-after]')} />}
    </MTile>
  );
}
