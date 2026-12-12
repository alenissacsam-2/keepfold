import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Board, Row, State } from '../Board';
import Button from '../Button';
import { post, setReview, undoReceipt, type Receipt } from '../actions';
import { api } from '../api';
import { TodayBoard, useCardRoot } from '../cards';
import { confirmDialog, toast } from '../feedback';
import { poll } from '../job';
import { loadSection, peekSection, putSection } from '../lifecycle';
import { makers, todayCards } from '../makers';
import { show } from '../route';
import type { Screen } from '../screens';
import './tonight.css';

/* R2 Today's wrap-up (app.js renderTonight 2380-2414): one GET holds every board. Today's 5 is
   Needs you's own board, answered through Needs you's endpoints. Every text is the server's. */
/* eslint-disable @typescript-eslint/no-explicit-any */
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;
const hhmm = (s: number) => {
  const t = new Date(s * 1000);
  return `${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`;
};

// a job a button starts (app.js job()): too little free space asks first, then the job line follows it
async function startJob(path: string, body: object): Promise<unknown> {
  const r = await post<{ disk?: string }>(path, body);
  if (r?.disk) {
    confirmDialog({ title: 'Not enough free space', ok: 'Continue anyway', body: <p>{r.disk}</p>, run: () => startJob(path, { ...body, override: true }) });
    return null;
  }
  if (r) void poll();
  return r;
}

/* ---- Today: 24 cells, the counts as four figures, the sources as chips ---- */
function Today({ d }: { d: any }) {
  const c = d.counts;
  const empty = !d.pulse.some((x: any) => x.n);
  if (empty) return <p className="rc-empty">Nothing recorded today yet.</p>;
  const s = (n: number) => (n === 1 ? '' : 's');
  const figs: [number, string][] = [
    [c.added, `page${s(c.added)} added`], [c.changed, `page${s(c.changed)} changed`],
    [c.chat_turns, `chat turn${s(c.chat_turns)}`], [c.recorded, `thing${s(c.recorded)} recorded by AI apps`],
  ];
  return (
    <div className="td">
      <div className="pulse">
        {d.pulse.map((x: any, i: number) => {
          const label = `${x.from}–${x.to}: ${plural(x.n, 'event')}`;
          return <span key={i} className={`pcell l${x.level}${i === d.hour ? ' now' : ''}`} role="img" aria-label={label} title={label} aria-current={i === d.hour ? 'time' : undefined} />;
        })}
      </div>
      <div className="pticks" aria-hidden="true">
        {[0, 6, 12, 18].map((h) => <span key={h} className={`t${h}`}>{h}</span>)}
      </div>
      <ul className="figs">
        {figs.map(([n, l]) => (
          <li key={l}>
            <span className="fig-n">{n}</span>
            <span className="fig-l">{l}</span>
          </li>
        ))}
      </ul>
      {d.sources.length > 0 && (
        <ul className="chips">
          {d.sources.map((s: any) => <li key={s.source} className="rc-chip">{`${s.source}: ${s.n}`}</li>)}
        </ul>
      )}
    </div>
  );
}

/* ---- Night shift (NUI D8 10): last night's events with Undo, each step's health, the Sunday line ---- */
type NightData = { of: unknown; health: any; letter: any };
let nightCache: NightData | null = null; // one fetch per tonight answer
const NIGHT_DID: Record<string, (n: number) => string> = {
  filed: (n) => `Filed ${plural(n, 'chat')}`, linked: (n) => `Linked ${plural(n, 'chat')} to pages`,
  proposed: () => 'Found a page that needs you', change: () => 'Saved a guess about you',
};
const NIGHT_WAIT: Record<string, string> = { wait_idle: 'Waiting for the PC to be idle and plugged in.', wait_model: 'Waiting for the search model. Setup can download it.' };

function passRow(p: any) {
  const [s, word, sub]: [any, string, string] = p.fails
    ? [p.state === 'ok' ? 'warn' : p.state, 'Failed', `Failed ${plural(p.fails, 'time')} in a row since ${hhmm(p.first_fail)} (${p.last_error}). Keepfold tries again on its next pass.`]
    : p.waiting ? ['warn', 'Waiting', NIGHT_WAIT[p.waiting] || 'Waiting for its next chance to run.']
      : p.last_ok != null ? ['ok', 'Done', `Last done ${hhmm(p.last_ok)}`] : ['off', 'Not run yet', 'Runs on its own when Keepfold is open.'];
  return <Row key={p.name ?? p.label} title={p.label} value={<State s={s} word={word} />} sub={sub} />;
}

function Night({ d }: { d: any }) {
  const [c, setC] = useState<NightData | null>(nightCache && nightCache.of === d.night ? nightCache : null);
  useEffect(() => {
    if (nightCache && nightCache.of === d.night) return setC(nightCache);
    let live = true;
    void Promise.all([api('/api/night').catch(() => null), api('/api/night/letter').catch(() => null)]).then(([health, letter]) => {
      nightCache = { of: d.night, health, letter };
      if (live) setC(nightCache);
    });
    return () => {
      live = false;
    };
  }, [d.night]);
  const n = d.night || { events: [] };
  if (!c) return <Board title={n.title || 'Night shift'} note={n.day}><p className="pad"><State s="off" word="Loading…" /></p></Board>;
  const week = c.letter && c.letter.week;
  const live = n.events.reduce((k: number, e: any) => k + e.in_effect, 0);
  const undo = () => {
    if (!live) return;
    confirmDialog({
      title: 'Undo last night?', ok: 'Undo',
      body: <p>{`Everything the Night shift did on ${n.day} that is still in place goes back. Anything you changed since stays as you made it. Pages you approved stay.`}</p>,
      run: () => post<any>('/api/night/undo', {}).then((r) => {
        if (!r) return;
        toast.ok(`Undone: ${plural(r.undone, 'change')}.` + (r.kept ? ` ${r.kept} you changed since stayed as you made them.` : ''));
        void loadSection('tonight');
      }),
    });
  };
  return (
    <>
      {week && <Board title="This week" note="Sunday"><p className="pad">{week.text}</p></Board>}
      <Board title={n.title || 'Night shift'} note={n.day}>
        {n.events.length === 0 && <p className="rc-empty pad">Nothing from last night. When the Night shift files or reads your chats, it shows here the next morning.</p>}
        {n.events.map((e: any) => (
          <Row key={e.id} title={(NIGHT_DID[e.kind] || ((k: number) => `Made ${plural(k, 'change')}`))(e.n)} value={e.time}
            sub={e.in_effect >= e.n ? null : e.in_effect ? `${e.in_effect} of ${e.n} still in place` : 'Undone or changed since'} />
        ))}
        {n.events.length > 0 && (
          <div className="pad inline">
            <Button aria-label={`Undo last night (${n.day})`} aria-disabled={!live} onClick={undo}>{n.undo || 'Undo last night'}</Button>
          </div>
        )}
        {c.health && c.health.passes ? c.health.passes.map(passRow) : <p className="pad"><State s="bad" word="Step health is not available right now." /></p>}
      </Board>
    </>
  );
}

/* ---- What AI apps learned today: one group per client, Undo for the session is a job ---- */
function Learned({ d }: { d: any }) {
  return (
    <Board title="What AI apps learned today" note={String(d.learned.reduce((k: number, g: any) => k + g.rows.length, 0))}>
      {d.learned.length === 0 && <p className="rc-empty pad">No AI app saved anything today.</p>}
      {d.learned.map((g: any) => (
        <div key={g.session} role="group" aria-label={`${g.client}: ${plural(g.rows.length, 'change')}`}>
          <Row title={g.client} value={plural(g.rows.length, 'change')} sub={`Session ${g.session}`} actions={
            <Button aria-label={`Undo everything ${g.client} saved in session ${g.session}`}
              onClick={() => confirmDialog({
                title: `Undo ${g.client}’s session?`, ok: 'Undo',
                body: <p>{`Everything ${g.client} saved in session ${g.session} is reverted, including the ${plural(g.rows.length, 'change')} listed here. This cannot be redone from the app.`}</p>,
                run: () => startJob('/api/tonight/undo', { session: g.session }),
              })}>
              Undo
            </Button>} />
          {g.rows.map((x: any, i: number) => <Row key={i} title={x.text} value={x.id} sub={x.time} />)}
        </div>
      ))}
    </Board>
  );
}

/* ---- Saves: the day's receipts, each with Undo until it is undone ---- */
type Rcpt = Receipt & { time: string; lines: string[] };
function Saves({ dep }: { dep: unknown }) {
  const [s, setS] = useState<{ rs?: Rcpt[]; err?: string }>({});
  useEffect(() => {
    let live = true; // read again each time Today's wrap-up is drawn (app.js)
    api('/api/receipts').then(
      (r) => live && setS({ rs: r && Array.isArray(r.receipts) ? r.receipts : [] }),
      (e: Error) => live && setS({ err: e.message }),
    );
    return () => {
      live = false;
    };
  }, [dep]);
  let body: ReactNode;
  if (s.err) body = <p className="pad"><State s="bad" word={s.err} /></p>;
  else if (!s.rs) body = <p className="pad"><State s="off" word="Loading…" /></p>;
  else if (!s.rs.length) body = <p className="rc-empty pad">Nothing saved today.</p>;
  else {
    body = s.rs.map((r) => (
      <Row key={r.id} title={r.text} value={r.undone ? `${r.time}, undone` : r.time}
        sub={r.lines.length ? r.lines.map((l, i) => <span key={i} className="rc-line">{l}</span>) : null}
        actions={r.undone ? null : <Button aria-label={`Undo: ${r.text}`} onClick={() => undoReceipt(r)}>Undo</Button>} />
    ));
  }
  return <Board title="Saves">{body}</Board>;
}

function Tonight({ d }: { d: any }) {
  const root = useRef<HTMLDivElement>(null);
  useCardRoot(root);
  const rv = d.review || {};
  useEffect(() => setReview(rv.count), [rv.count]);
  // a review answer replaces the view's `review` and draws again (app.js act())
  const cx = useMemo(() => ({ commit: (r: unknown) => putSection('tonight', { ...(peekSection('tonight') as object), review: r }) }), []);
  const paused: { label: string }[] = rv.paused || [];
  return (
    <div ref={root}>
      <Board title="Today" note={d.day}><Today d={d} /></Board>
      <TodayBoard cards={todayCards(rv, makers(cx))} guesses={Number(rv.guesses) || 0} extra={
        <div className="rc-extra">
          <Button variant="quiet" onClick={() => show('review', true)}>Open Needs you</Button>
          {paused.length > 0 && <p className="rc-empty">{`Needs you stopped offering ${paused.map((p) => p.label).join(', ')}; Status has Resume.`}</p>}
        </div>} />
      <Night d={d} />
      <Learned d={d} />
      <Saves dep={d} />
      {d.studies !== false && (
        <Board title="Tomorrow" note={d.tomorrow_day}>
          {d.tomorrow.length === 0 && <p className="rc-empty pad">Nothing due tomorrow.</p>}
          {d.tomorrow.map((x: any, i: number) => <Row key={i} title={x.title} value={x.subject} />)}
          {d.tomorrow.length > 0 && <p className="pad rc-empty">A 2-minute cold check tomorrow: ask any AI app <code>/keepfold review</code>.</p>}
        </Board>
      )}
    </div>
  );
}

export const screen: Screen = (d) => <Tonight d={d} />;
