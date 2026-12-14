import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Row, State } from '../Board';
import NewTodayDot from '../NewTodayDot';
import { Card, Empty } from './card';
import { chipped } from './r3a';
import Button from '../Button';
import { job, post, setReview, undoReceipt, type Receipt } from '../actions';
import { api } from '../api';
import { TodayBoard, useCardRoot } from '../cards';
import { confirmDialog, toast } from '../feedback';
import { t, tn, tr } from '../i18n';
import { loadSection, peekSection, putSection } from '../lifecycle';
import { makers, todayCards } from '../makers';
import { show } from '../route';
import type { Screen } from '../screens';
import './tonight.css';

/* R2 Today's wrap-up (app.js renderTonight 2380-2414): one GET holds every board. Today's 5 is
   Needs you's own board, answered through Needs you's endpoints. Every text is the server's. */
/* eslint-disable @typescript-eslint/no-explicit-any */
const hhmm = (s: number) => {
  const d = new Date(s * 1000);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
};

/* ---- Today: 24 cells, the counts as four figures, the sources as chips ---- */
function Today({ d }: { d: any }) {
  const c = d.counts;
  const empty = !d.pulse.some((x: any) => x.n);
  if (empty) {
    return (
      <Empty kind="first" action={<Button onClick={() => show('connect', true)}>{t('Connect an AI app')}</Button>}>
        <span className="rc-empty">{t('Nothing recorded today yet.')}</span> {t('What an AI app saves shows here.')}
      </Empty>
    );
  }
  const figs: [number, string][] = [
    [c.added, tn(c.added, 'page added', 'pages added')], [c.changed, tn(c.changed, 'page changed', 'pages changed')],
    [c.chat_turns, tn(c.chat_turns, 'chat turn', 'chat turns')], [c.recorded, tn(c.recorded, 'thing recorded by AI apps', 'things recorded by AI apps')],
  ];
  return (
    <div className="td">
      <div className="pulse">
        {d.pulse.map((x: any, i: number) => {
          const label = t('{from}–{to}: {events}', { from: x.from, to: x.to, events: tn(x.n, '{n} event', '{n} events') });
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
  filed: (n) => tn(n, 'Filed {n} chat', 'Filed {n} chats'), linked: (n) => tn(n, 'Linked {n} chat to pages', 'Linked {n} chats to pages'),
  proposed: () => t('Found a page that needs you'), change: () => t('Saved a guess about you'),
};
const NIGHT_WAIT: Record<string, string> = { wait_idle: t('Waiting for the PC to be idle and plugged in.'), wait_model: t('Waiting for the search model. Setup can download it.') };

// the step names (night/health.py PASSES) and their labels
const PASS_LABEL: Record<string, string> = {
  live_import: t('Live import'), watched_folders: t('Watched folders'), forget: t('Forgetting'), rollups: t('Rollup pages'), tidy: t('About-me tidy'),
  safety_net: t('Chat safety net'), fact_harvest: t('Facts from chats'), chat_import: t('Chat import'), rules_refresh: t('Rules files'),
  updates: t('Update check'), piggyback: t('Facts after a Chat turn'),
};

function passRow(p: any) {
  const [s, word, sub]: [any, string, string] = p.fails
    ? [p.state === 'ok' ? 'warn' : p.state, t('Failed'), tn(p.fails, 'Failed {n} time in a row since {when} ({error}). Keepfold tries again on its next pass.', 'Failed {n} times in a row since {when} ({error}). Keepfold tries again on its next pass.', { when: hhmm(p.first_fail), error: p.last_error })]
    : p.waiting ? ['warn', t('Waiting'), NIGHT_WAIT[p.waiting] || t('Waiting for its next chance to run.')]
      : p.last_ok != null ? ['ok', t('Done'), t('Last done {when}', { when: hhmm(p.last_ok) })] : ['off', t('Not run yet'), t('Runs on its own when Keepfold is open.')];
  return <Row key={p.name ?? p.label} title={PASS_LABEL[p.name] ?? p.label} value={<State s={s} word={word} />} sub={sub} />;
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
  if (!c) return <Card title={t('Night shift')} note={n.day}><p className="pad"><State s="off" word={t('Loading…')} /></p></Card>;
  const week = c.letter && c.letter.week;
  const live = n.events.reduce((k: number, e: any) => k + e.in_effect, 0);
  const undo = () => {
    if (!live) return;
    confirmDialog({
      title: t('Undo last night?'), ok: t('Undo'),
      body: <p>{t('Everything the Night shift did on {day} that is still in place goes back. Anything you changed since stays as you made it. Pages you approved stay.', { day: n.day })}</p>,
      run: () => post<any>('/api/night/undo', {}).then((r) => {
        if (!r) return;
        toast.ok(tn(r.undone, 'Undone: {n} change.', 'Undone: {n} changes.') + (r.kept ? ' ' + t('{kept} you changed since stayed as you made them.', { kept: String(r.kept) }) : ''));
        void loadSection('tonight');
      }),
    });
  };
  return (
    <>
      {week && <Card title={t('This week')} note={t('Sunday')}><p className="pad">{week.text}</p></Card>}
      <Card title={t('Night shift')} note={n.day}>
        {n.events.length === 0 && <p className="rc-empty pad">{t('Nothing from last night. When the Night shift files or reads your chats, it shows here the next morning.')}</p>}
        {n.events.map((e: any) => (
          <Row key={e.id} title={(NIGHT_DID[e.kind] || ((k: number) => tn(k, 'Made {n} change', 'Made {n} changes')))(e.n)} value={e.time}
            sub={e.in_effect >= e.n ? null : e.in_effect ? t('{done} of {n} still in place', { done: String(e.in_effect), n: String(e.n) }) : t('Undone or changed since')} />
        ))}
        {n.events.length > 0 && (
          <div className="pad inline">
            <Button aria-label={t('Undo last night ({day})', { day: n.day })} aria-disabled={!live} onClick={undo}>{t('Undo last night')}</Button>
          </div>
        )}
        {c.health && c.health.passes ? c.health.passes.map(passRow) : <p className="pad"><State s="bad" word={t('Step health is not available right now.')} /></p>}
      </Card>
    </>
  );
}

/* ---- What AI apps learned today: one group per client, Undo for the session is a job ---- */
function Learned({ d }: { d: any }) {
  return (
    <Card title={t('What AI apps learned today')} note={String(d.learned.reduce((k: number, g: any) => k + g.rows.length, 0))}>
      {d.learned.length === 0 && <p className="rc-empty pad">{t('No AI app saved anything today.')}</p>}
      {d.learned.map((g: any) => (
        <div key={g.session} role="group" aria-label={t('{client}: {changes}', { client: g.client, changes: tn(g.rows.length, '{n} change', '{n} changes') })}>
          <Row title={g.client} value={tn(g.rows.length, '{n} change', '{n} changes')} sub={t('Session {session}', { session: String(g.session) })} actions={
            <Button aria-label={t('Undo everything {client} saved in session {session}', { client: g.client, session: String(g.session) })}
              onClick={() => confirmDialog({
                title: t('Undo {client}’s session?', { client: g.client }), ok: t('Undo'),
                body: <p>{t('Everything {client} saved in session {session} is reverted, including the {changes} listed here. This cannot be redone from the app.', { client: g.client, session: String(g.session), changes: tn(g.rows.length, '{n} change', '{n} changes') })}</p>,
                run: () => job('/api/tonight/undo', { session: g.session }),
              })}>
              {t('Undo')}
            </Button>} />
          {g.rows.map((x: any, i: number) => <Row key={i} title={x.text} value={x.id} sub={x.time} />)}
        </div>
      ))}
    </Card>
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
  else if (!s.rs) body = <p className="pad"><State s="off" word={t('Loading…')} /></p>;
  else if (!s.rs.length) body = <p className="rc-empty pad">{t('Nothing saved today.')}</p>;
  else {
    body = s.rs.map((r) => (
      <Row key={r.id} title={r.text} value={r.undone ? t('{time}, undone', { time: r.time }) : r.time}
        sub={r.lines.length ? r.lines.map((l, i) => <span key={i} className="rc-line">{l}</span>) : null}
        actions={r.undone ? null : <Button aria-label={t('Undo: {text}', { text: r.text })} onClick={() => undoReceipt(r)}>{t('Undo')}</Button>} />
    ));
  }
  return <Card title={t('Saves')}>{body}</Card>;
}

function Tonight({ d }: { d: any }) {
  const root = useRef<HTMLDivElement>(null);
  useCardRoot(root);
  const rv = d.review || {};
  useEffect(() => setReview(rv.count), [rv.count]);
  // a review answer replaces the view's `review` and draws again (app.js act())
  const cx = useMemo(() => ({ commit: (r: unknown) => putSection('tonight', { ...(peekSection('tonight') as object), review: r }) }), []);
  const paused: { label: string }[] = rv.paused || [];
  const recorded = Number(d.counts?.recorded) || 0;
  return (
    <div ref={root}>
      {recorded > 0 && <div className="r3a-new"><NewTodayDot>{tn(recorded, '{n} thing recorded by AI apps today', '{n} things recorded by AI apps today')}</NewTodayDot></div>}
      <Card title={t('Today')} note={d.day}><Today d={d} /></Card>
      <TodayBoard cards={todayCards(rv, makers(cx)).map(chipped)} guesses={Number(rv.guesses) || 0} extra={
        <div className="rc-extra">
          <Button variant="quiet" onClick={() => show('review', true)}>{t('Open Needs you')}</Button>
          {paused.length > 0 && <p className="rc-empty">{t('Needs you stopped offering {list}; Status has Resume.', { list: paused.map((p) => p.label).join(', ') })}</p>}
        </div>} />
      <Night d={d} />
      <Learned d={d} />
      <Saves dep={d} />
      {d.studies !== false && (
        <Card title={t('Tomorrow')} note={d.tomorrow_day}>
          {d.tomorrow.length === 0 && <p className="rc-empty pad">{t('Nothing due tomorrow.')}</p>}
          {d.tomorrow.map((x: any, i: number) => <Row key={i} title={x.title} value={x.subject} />)}
          {d.tomorrow.length > 0 && <p className="pad rc-empty">{tr('A 2-minute cold check tomorrow: ask any AI app {cmd}.', { cmd: <code>/keepfold review</code> })}</p>}
        </Card>
      )}
    </div>
  );
}

export const screen: Screen = (d) => <Tonight d={d} />;
