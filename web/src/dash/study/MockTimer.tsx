import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Bars, Btn, Tile } from '../../kit';
import { t } from '../../i18n';
import { confirmDialog, toast } from '../../feedback';
import { dapi } from '../api';
import { copyText } from '../copy';
import { LIVE } from '../mode';
import { pollNow, type PathRow } from '../store';
import { begin, body, clock, left, next, points, sat, stop, sync, type Marks, type Sitting } from './timed';

// The timed paper on a placement path: the sections of an online test (quant, logical, verbal, coding) with a countdown each, then the
// marks typed in, logged by POST /api/study/mock as an assessment of kind mock. The questions are the test platform's own; this page
// keeps time and the score. The trend under it is the server's fold of past sittings. The countdown is drawn, not announced: the
// clock is a timer the reader can ask for, and the status line speaks when a section starts or ends and at 5 and 1 minutes left. Nothing moves, so reduced
// motion changes nothing here. In a snapshot there is no app to log to, so the paper is shown and the button copies a prompt.
const WORD: Record<string, string> = { quant: t('Quantitative'), logical: t('Logical reasoning'), verbal: t('Verbal'), coding: t('Coding') };
const word = (id: string) => WORD[id] ?? id;
// The sitting is kept per path in sessionStorage, so it survives a trip to another page of the app (shortcut: this tab only, a closed tab ends it)
const keyOf = (p: PathRow) => `keepfold-mock-sitting:${p.id}`;
function keptSitting(key: string): Sitting | null {
  try {
    const s = JSON.parse(sessionStorage.getItem(key) ?? 'null') as Sitting | null;
    return s ? sync(s, Date.now()) : null; // a clock that ran on while away: the sections that ended are closed
  } catch {
    return null; // storage off, or a value that is not a sitting
  }
}

function Running({ sit, now, onNext, onStop }: { sit: Sitting; now: number; onNext: () => void; onStop: () => void }) {
  const sec = sit.sections[sit.at], total = sec.minutes * 60, rest = left(sit, now), last = sit.at + 1 === sit.sections.length;
  return (
    <div className="st4-mock-run">
      <p className="t-label">{t('Section {n} of {m}', { n: sit.at + 1, m: sit.sections.length })}</p>
      <h3 className="t-title st4-mock-name">{word(sec.id)}</h3>
      <p className="st4-clock t-data" role="timer" aria-live="off" aria-label={t('{name}: time left', { name: word(sec.id) })}>{clock(rest)}</p>
      <span className="st4-steps" aria-hidden="true"><i style={{ width: `${Math.round((100 * (total - rest)) / total)}%` }} /></span>
      <div className="st4-mock-btns">
        <Btn variant="secondary" onClick={onNext}>{last ? t('Finish paper') : t('Next section')}</Btn>
        <Btn variant="ghost" onClick={onStop}>{t('Stop')}</Btn>
      </div>
    </div>
  );
}

function Score({ sit, done }: { sit: Sitting; done: (saved: boolean) => void }) {
  const rows = sat(sit), [marks, setMarks] = useState<Marks>({}), [err, setErr] = useState(''), [saving, setSaving] = useState(false), first = useRef<HTMLInputElement>(null);
  useEffect(() => first.current?.focus(), []);
  const set = (id: string, key: 'correct' | 'total', v: string) => { setMarks({ ...marks, [id]: { ...(marks[id] ?? { correct: '', total: '' }), [key]: v } }); setErr(''); };
  // typed marks are not saved yet: a confirm before they go (an empty paper leaves at once)
  const discard = () => {
    if (!Object.values(marks).some((m) => m.correct || m.total)) return done(false);
    confirmDialog({
      title: t('Discard the marks?'), ok: t('Discard'), cancelFirst: true,
      body: <p>{t('The marks you typed are not saved. This cannot be undone.')}</p>,
      run: () => done(false),
    });
  };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (saving) return;
    const b = body(rows, marks);
    if ('none' in b) return setErr(t('Type the marks for at least one section.'));
    if ('bad' in b) return setErr(t('{name}: use whole numbers, with at least 1 question and correct up to the questions.', { name: word(b.bad) }));
    setSaving(true);
    try {
      await dapi('/api/study/mock', b);
      await pollNow(); // the trend shows the new sitting
      toast(t('Paper saved.'));
      done(true);
    } catch (x) {
      setErr((x as Error).message || t('That did not save. Try again.')); // the marks are kept
      setSaving(false);
    }
  };
  return (
    <form className="st4-mock-score" onSubmit={(e) => void save(e)} noValidate>
      <p>{rows.length ? t('The paper is over. Type your marks.') : t('No section was sat.')}</p>
      {rows.map((r, i) => (
        <fieldset key={r.id} className="st4-np-f st4-mock-f">
          <legend>{word(r.id)} <span className="t-soft">{t('{time} used', { time: clock(r.seconds) })}</span></legend>
          <label>{t('Correct')}<input ref={i ? undefined : first} className="st4-np-in" inputMode="numeric" autoComplete="off" value={marks[r.id]?.correct ?? ''} onChange={(e) => set(r.id, 'correct', e.target.value)} /></label>
          <label>{t('Questions')}<input className="st4-np-in" inputMode="numeric" autoComplete="off" value={marks[r.id]?.total ?? ''} onChange={(e) => set(r.id, 'total', e.target.value)} /></label>
        </fieldset>
      ))}
      {err && <p className="st4-rv-err" role="alert">{err}</p>}
      <div className="st4-mock-btns">
        {rows.length > 0 && <Btn variant="primary" type="submit" disabled={saving} aria-busy={saving || undefined}>{t('Save paper')}</Btn>}
        <Btn variant="ghost" onClick={discard}>{rows.length ? t('Discard') : t('Close')}</Btn>
      </div>
    </form>
  );
}

/** What the clock says to a screen reader, once per change of section: a section started, one is over, or the paper is. */
function useStatus(sit: Sitting | null, now: number): string {
  // `before` starts at the sitting found on mount, so a kept sitting is not announced as started again
  const [note, setNote] = useState(''), before = useRef(sit && { at: sit.at, over: sit.over }), warned = useRef(0); // warned: the last minute mark said for this section (5 or 1)
  useEffect(() => {
    const was = before.current;
    before.current = sit && { at: sit.at, over: sit.over };
    if (!sit) return setNote('');
    const at = sit.sections[sit.at], name = word(at.id), prev = sit.at ? word(sit.sections[sit.at - 1].id) : '';
    if (!was) setNote(t('Started. {name}, {n} minutes.', { name, n: at.minutes }));
    else if (sit.over && !was.over) setNote(t('The paper is over. Type your marks.'));
    else if (sit.at !== was.at) {
      warned.current = 0;
      setNote(t('{done} is over. Next: {name}, {n} minutes.', { done: prev, name, n: at.minutes }));
    } else if (!sit.over) {
      const rest = left(sit, now);
      if (rest <= 60 && at.minutes > 1 && warned.current !== 1) { warned.current = 1; setNote(t('1 minute left in {name}.', { name })); }
      else if (rest <= 300 && at.minutes > 5 && warned.current === 0) { warned.current = 5; setNote(t('5 minutes left in {name}.', { name })); }
    }
  }, [sit?.at, sit?.over, now]); // eslint-disable-line react-hooks/exhaustive-deps
  return note;
}

function Trend({ mock }: { mock: NonNullable<PathRow['mock']> }) {
  const rows = mock.sections.flatMap((s) => { const pts = points(mock.trend?.[s.id]); return pts.length ? [{ id: s.id, pts }] : []; });
  if (!rows.length) return <p className="t-soft">{t('Your timed papers show here as a trend for each section.')}</p>;
  return (
    <ul className="st4-mock-trend" aria-label={t('Score trend by section')}>
      {rows.map(({ id, pts }) => {
        const end = pts[pts.length - 1];
        return (
          <li key={id}>
            <span className="st4-mock-sec">{word(id)}</span>
            <span className="st4-mock-bars"><Bars values={pts.map((p) => p.pct)} lit={pts.length - 1} label={`${word(id)}: ${pts.map((p) => `${p.pct}%`).join(', ')}`} tips={pts.map((p) => `${p.day} ${p.text}`)} /></span>
            <span className="t-soft st4-mock-n">{t('{pct}% · {sec} s a question', { pct: end.pct, sec: end.pace })}</span>
          </li>
        );
      })}
    </ul>
  );
}

export default function MockTimer({ p }: { p: PathRow }) {
  const mock = p.mock, key = keyOf(p);
  const [sit, setSit] = useState<Sitting | null>(() => keptSitting(key)), [now, setNow] = useState(() => Date.now()), note = useStatus(sit, now);
  const running = !!sit && !sit.over;
  useEffect(() => {
    try {
      if (sit) sessionStorage.setItem(key, JSON.stringify(sit));
      else sessionStorage.removeItem(key);
    } catch {
      /* storage off: the sitting lives in this page only */
    }
  }, [sit, key]);
  useEffect(() => {
    if (!running) return;
    const id = setInterval(() => { const n = Date.now(); setNow(n); setSit((s) => (s && sync(s, n))); }, 1000);
    return () => clearInterval(id);
  }, [running]);
  useEffect(() => {
    if (!running) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; }; // a reload or a closed window asks first
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [running]);
  if (!mock?.sections.length) return null;
  const minutes = mock.sections.reduce((n, s) => n + s.minutes, 0);
  const go = (f: (s: Sitting, n: number) => Sitting) => { const n = Date.now(); setNow(n); setSit((s) => (s && f(s, n))); };
  return (
    <Tile as="section" className="st4-tile st4-mock" data-k="paper" aria-labelledby="st4-m-h">
      <h2 id="st4-m-h" className="t-label">{t('Timed paper')}</h2>
      <p className="visually-hidden" role="status" aria-live="polite" aria-atomic="true">{note}</p>
      {!sit && (
        <>
          <p className="t-soft">{`${mock.sections.map((s) => `${word(s.id)} ${t('{n} min', { n: s.minutes })}`).join(' · ')} · ${t('{n} min in all', { n: minutes })}`}</p>
          {LIVE
            ? <Btn variant="primary" className="st4-mock-go" onClick={() => { const n = Date.now(); setNow(n); setSit(begin(mock.sections, n)); }}>{t('Start the paper')}</Btn>
            : <Btn variant="secondary" className="st4-mock-go" onClick={() => void copyText('/keepfold mock paper')} data-sound="keep">{t('Copy mock paper prompt')}</Btn>}
          <Trend mock={mock} />
        </>
      )}
      {sit && !sit.over && <Running sit={sit} now={now} onNext={() => go(next)} onStop={() => go(stop)} />}
      {sit?.over && <Score sit={sit} done={() => setSit(null)} />}
    </Tile>
  );
}
