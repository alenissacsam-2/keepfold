import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Btn, Pill, Roll, Status, Tile } from '../kit';
import { job, post, setReview, undoReceipt, type Receipt } from '../actions';
import { api } from '../api';
import { confirmDialog, toast } from '../feedback';
import { fmt, t, tn, tr } from '../i18n';
import { loadSection, peekSection, putSection } from '../lifecycle';
import { Fold } from '../cards';
import Tip from '../Tip';
import { makers, todayCards } from '../makers';
import { show } from '../route';
import type { Screen } from '../screens';
import { AppLogo } from '../logos';
import { receiptText, sourceName } from '../receiptText';
import { shownTitle } from '../titleText';
import Activity from './activity';
import { byHour } from './hours';
import { item, QueueView } from './queue';
import { chipped } from './vocab';
import './tonight.css';

/* Today's wrap-up: one GET holds every board. The questions are Needs you's own, answered through Needs you's endpoints; what the
   day kept is one log in time order, grouped by hour. Every text is the server's. */
/* eslint-disable @typescript-eslint/no-explicit-any */
const hhmm = (s: number) => {
  const d = new Date(s * 1000);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
};

/** "Mon, 21 Dec": a server day (YYYY-MM-DD) in the page's words; noon keeps it off a time-zone edge. */
const dayWords = (day: string) => fmt.date(day + 'T12:00', { weekday: 'short', day: 'numeric', month: 'short' }) || day;

/** A tile with a heading line: the title, then a quiet note (a day, a count). */
function Panel({ title, note, id, wide, children }: { title: string; note?: ReactNode; id: string; wide?: boolean; children: ReactNode }) {
  return (
    <Tile as="section" id={id} className="wu-panel" data-wide={wide || undefined} aria-labelledby={`${id}-h`}>
      <div className="wu-head">
        <h2 id={`${id}-h`} className="t-title">{title}</h2>
        {note != null && <span className="wu-note">{note}</span>}
      </div>
      {children}
    </Tile>
  );
}

/** A line of a tile: a title and a small line under it, a value at the right, answers after it. */
function Row({ title, value, sub, actions, id }: { title: ReactNode; value?: ReactNode; sub?: ReactNode; actions?: ReactNode; id?: string }) {
  return (
    <div className="wu-row" data-id={id}>
      <div className="wu-main">
        <p className="wu-t">{title}</p>
        {sub != null && sub !== '' && <p className="wu-s">{sub}</p>}
      </div>
      {value != null && <span className="wu-v">{value}</span>}
      {actions}
    </div>
  );
}

type Mood = 'ok' | 'warn' | 'bad' | 'off';

const Quiet = ({ children }: { children: ReactNode }) => <p className="wu-quiet">{children}</p>;

/* ---- Today: 24 cells, the counts as four figures, the sources as chips ---- */
function Today({ d }: { d: any }) {
  const c = d.counts;
  const empty = !d.pulse.some((x: any) => x.n);
  if (empty) {
    return (
      <Panel id="today" title={t('Today')} note={dayWords(d.day)} wide>
        <Quiet><span className="wu-em">{t('Nothing recorded today yet.')}</span> {t('What an AI app saves shows here.')}</Quiet>
        <Btn sm onClick={() => show('connect', true)}>{t('Connect an AI app')}</Btn>
      </Panel>
    );
  }
  const busy = d.pulse.flatMap((x: any, i: number) => (x.n || i === d.hour ? [i] : []));
  let lo = Math.max(0, Math.min(...busy) - 1), hi = Math.min(23, Math.max(...busy) + 1); // the busy hours with an hour of room, at least 8 cells
  if (hi - lo < 7) { hi = Math.min(23, lo + 7); lo = Math.max(0, hi - 7); }
  const hours: any[] = d.pulse.slice(lo, hi + 1);
  const first = lo;
  const cols = { gridTemplateColumns: `repeat(${hours.length}, minmax(0, 1fr))` };
  const figs: [number, string][] = [
    [c.added, tn(c.added, 'page added', 'pages added')], [c.changed, tn(c.changed, 'page changed', 'pages changed')],
    [c.chat_turns, tn(c.chat_turns, 'chat turn', 'chat turns')], [c.recorded, tn(c.recorded, 'thing recorded by AI apps', 'things recorded by AI apps')],
    ...(c.imported ? [[c.imported, tn(c.imported, 'thing imported', 'things imported')] as [number, string]] : []),
  ];
  const shown = figs.filter(([n]) => n > 0); // a count of zero is no news
  return (
    <Panel id="today" title={t('Today')} note={dayWords(d.day)} wide>
      <div className="wu-pulse k-bars-row" style={cols}>
        {hours.map((x: any, k: number) => {
          const i = first + k;
          const label = t('{from}–{to}: {events}', { from: x.from, to: x.to, events: tn(x.n, '{n} event', '{n} events') });
          return <Tip key={i} label={label} side="bottom"><b data-l={x.level} data-lit={i === d.hour || undefined} role="img" aria-label={label} aria-current={i === d.hour ? 'time' : undefined} /></Tip>;
        })}
      </div>
      <div className="wu-ticks" aria-hidden="true" style={cols}>
        {hours.map((x: any, k: number) => (first + k) % 3 === 0 && <span key={k} style={{ gridColumn: k + 1 }}>{x.from.slice(0, 2)}</span>)}
      </div>
      {shown.length === 0 ? <Quiet>{t('Nothing from AI apps today.')}</Quiet> : (
        <ul className="wu-figs">
          {shown.map(([n, l]) => (
            <li key={l}>
              <span className="wu-n t-display"><Roll value={Number(n)} /></span>
              <span className="wu-l">{l}</span>
            </li>
          ))}
        </ul>
      )}
      {d.sources.length > 0 && (
        <ul className="wu-chips">
          {d.sources.map((s: any) => <li key={s.source}><Pill>{`${sourceName(s.source)}: ${s.n}`}</Pill></li>)}
        </ul>
      )}
    </Panel>
  );
}

/* ---- Kept today: what AI apps saved, in time order by the hour; each app's session can be undone as a whole ---- */
function Kept({ d }: { d: any }) {
  const day = useMemo(() => byHour(d.learned), [d.learned]);
  const total = d.learned.reduce((k: number, g: any) => k + g.rows.length, 0);
  return (
    <Panel id="kept-today" title={t('Kept today')} note={total || undefined}>
      {total === 0 && <Quiet>{t('No AI app saved anything today.')}</Quiet>}
      {day.map((h) => (
        <section key={h.hour} className="wu-hour" aria-label={h.hour}>
          <h3 className="wu-hour-h t-data">{h.hour}</h3>
          <ol>
            {h.rows.map((x, i) => (
              <li key={`${x.session}:${x.id}:${i}`}>
                <span className="wu-time t-data">{x.time}</span>
                <span className="wu-what">{shownTitle(x.text)}</span>
                <span className="wu-by">{x.client}</span>
              </li>
            ))}
          </ol>
        </section>
      ))}
      {d.learned.map((g: any) => (
        <div key={g.session} role="group" aria-label={t('{client}: {changes}', { client: g.client, changes: tn(g.rows.length, '{n} change', '{n} changes') })}>
          <Row title={g.client} value={tn(g.rows.length, '{n} change', '{n} changes')} sub={t('Session {session}', { session: String(g.session) })} actions={
            <Btn sm aria-label={t('Undo everything {client} saved in session {session}', { client: g.client, session: String(g.session) })}
              onClick={() => confirmDialog({
                title: t('Undo {client}’s session?', { client: g.client }), ok: t('Undo'),
                body: <p>{t('Everything {client} saved in session {session} is reverted, including the {changes} listed here. This cannot be redone from the app.', { client: g.client, session: String(g.session), changes: tn(g.rows.length, '{n} change', '{n} changes') })}</p>,
                run: () => job('/api/tonight/undo', { session: g.session }),
              })}>
              {t('Undo')}
            </Btn>} />
        </div>
      ))}
    </Panel>
  );
}

/* ---- Night shift (last night's events with Undo, each step's health, the Sunday line) ---- */
type NightData = { of: unknown; health: any; letter: any };
let nightCache: NightData | null = null; // one fetch per tonight answer
const NIGHT_DID: Record<string, (n: number) => string> = {
  filed: (n) => tn(n, 'Filed {n} chat', 'Filed {n} chats'), linked: (n) => tn(n, 'Linked {n} chat to pages', 'Linked {n} chats to pages'),
  proposed: (n) => tn(n, 'Found {n} page that needs you', 'Found {n} pages that need you'), change: () => t('Saved a guess about you'),
};
type NightEvent = { id: string; kind: string; n: number; time: string; in_effect: number };
/** Rows in a run of the same kind (the list is newest first) become one: counts add up, the time is the run's span, oldest to newest. */
function groupNight(events: NightEvent[]): (NightEvent & { time: string })[] {
  const out: (NightEvent & { time: string })[] = [];
  let end = '';
  for (const e of events) {
    const last = out[out.length - 1];
    if (last && last.kind === e.kind) {
      last.n += e.n;
      last.in_effect += e.in_effect;
      last.time = e.time === end ? e.time : `${e.time}–${end}`;
    } else {
      out.push({ ...e });
      end = e.time;
    }
  }
  return out;
}
const NIGHT_WAIT: Record<string, string> = { wait_idle: t('Waiting for the PC to be idle and plugged in.'), wait_model: t('Waiting for the search model. Setup can download it.') };

// the step names (night/health.py PASSES) and their labels
const PASS_LABEL: Record<string, string> = {
  live_import: t('Live import'), watched_folders: t('Watched folders'), forget: t('Forgetting'), rollups: t('Rollup pages'), tidy: t('About-me tidy'),
  safety_net: t('Chat safety net'), fact_harvest: t('Facts from chats'), chat_import: t('Chat import'), rules_refresh: t('Rules files'),
  updates: t('Update check'), piggyback: t('Facts after a Chat turn'),
  auto_backup: t('Weekly backup'), catalog_sync: t('Page catalog sync'), sweep: t('Session cleanup'), file: t('File into topics'),
  extract: t('Read chats'),
};

// a step that ran and is not failing or waiting; the steps sit under one line, closed until the owner opens it
const ran = (p: any) => p.last_ok != null && !p.fails && !p.waiting;

// the one line the job list sits behind: closed always, and it says how many need a look, so a failing step is never hidden
function jobsLine(passes: any[]): string {
  const done = String(passes.filter(ran).length), total = String(passes.length), look = passes.filter((p) => p.fails || p.waiting).length;
  return look ? tn(look, '{done} of {total} jobs ran, {n} needs a look', '{done} of {total} jobs ran, {n} need a look', { done, total }) : t('{done} of {total} jobs ran', { done, total });
}

function passRow(p: any) {
  const [s, word, sub]: [Mood, string, string] = p.fails
    ? [p.state === 'ok' ? 'warn' : p.state, t('Failed'), tn(p.fails, 'Failed {n} time in a row since {when} ({error}). Keepfold tries again on its next pass.', 'Failed {n} times in a row since {when} ({error}). Keepfold tries again on its next pass.', { when: hhmm(p.first_fail), error: p.last_error })]
    : p.waiting ? ['warn', t('Waiting'), NIGHT_WAIT[p.waiting] || t('Waiting for its next chance to run.')]
      : p.last_ok != null ? ['ok', t('Done'), t('Last done {when}', { when: hhmm(p.last_ok) })] : ['off', t('Not run yet'), t('Runs on its own when Keepfold is open.')];
  const fix = p.waiting === 'wait_model' ? <Btn sm variant="ghost" onClick={() => show('setup', true)}>{t('Open Setup')}</Btn> : undefined; // the one step that waits on something the owner can do
  return <Row key={p.name ?? p.label} title={PASS_LABEL[p.name] ?? p.label} value={<Status s={s} word={word} />} sub={sub} actions={fix} />;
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
  if (!c) return <Panel id="night" title={t('Night shift')} note={dayWords(n.day)}><Status s="off" word={t('Loading…')} /></Panel>;
  const week = c.letter && c.letter.week;
  const live = n.events.reduce((k: number, e: any) => k + e.in_effect, 0);
  const undo = () => {
    if (!live) return;
    confirmDialog({
      title: t('Undo last night?'), ok: t('Undo'),
      body: <p>{t('Everything the Night shift did on {day} that is still in place goes back. Anything you changed since stays as you made it. Pages you approved stay.', { day: dayWords(n.day) })}</p>,
      run: () => post<any>('/api/night/undo', {}).then((r) => {
        if (!r) return;
        toast.ok(tn(r.undone, 'Undone: {n} change.', 'Undone: {n} changes.') + (r.kept ? ' ' + t('{kept} you changed since stayed as you made them.', { kept: String(r.kept) }) : ''));
        void loadSection('tonight');
      }),
    });
  };
  return (
    <>
      {week && <Panel id="week" title={t('This week')} note={t('Sunday')}><Quiet>{week.text}</Quiet></Panel>}
      <Panel id="night" title={t('Night shift')} note={dayWords(n.day)}>
        {n.events.length === 0 && <Quiet>{t('Nothing from last night. When the Night shift files or reads your chats, it shows here the next morning.')}</Quiet>}
        {groupNight(n.events).map((e) => (
          <Row key={e.id} title={(NIGHT_DID[e.kind] || ((k: number) => tn(k, 'Made {n} change', 'Made {n} changes')))(e.n)} value={e.time}
            sub={e.in_effect >= e.n ? null : e.in_effect ? t('{done} of {n} still in place', { done: String(e.in_effect), n: String(e.n) }) : t('Undone or changed since')}
            actions={e.kind === 'proposed' ? <Btn sm variant="ghost" onClick={() => show('review', true)}>{t('Open Needs you')}</Btn> : undefined} />
        ))}
        {n.events.length > 0 && (
          <div className="wu-acts">
            <Btn sm aria-label={t('Undo last night ({day})', { day: dayWords(n.day) })} aria-disabled={!live} onClick={undo}>{t('Undo last night')}</Btn>
          </div>
        )}
        {c.health && c.health.passes ? (
          <>
            {c.health.passes.some((p: any) => p.fails || p.waiting) && <Fold label={jobsLine(c.health.passes)}>{c.health.passes.map(passRow)}</Fold>}
          </>
        ) : <Status s="bad" word={t('Step health is not available right now.')} />}
      </Panel>
    </>
  );
}

/* ---- Saves: the day's receipts, each with Undo until it is undone ---- */
const APP = /^(claude|chatgpt|gemini|cursor|codex|openai|lmstudio|ollama)/; // the sources that have a mark; the rest (imported, the night shift) stay plain
type Rcpt = Receipt & { time: string; lines: string[] };
function Saves({ dep }: { dep: unknown }) {
  const [s, setS] = useState<{ rs?: Rcpt[]; err?: string }>({});
  useEffect(() => {
    let live = true; // read again each time Today's wrap-up is drawn
    api('/api/receipts').then(
      (r) => live && setS({ rs: r && Array.isArray(r.receipts) ? r.receipts : [] }),
      (e: Error) => live && setS({ err: e.message }),
    );
    return () => {
      live = false;
    };
  }, [dep]);
  let body: ReactNode;
  if (s.err) body = <Status s="bad" word={s.err} />;
  else if (!s.rs) body = <Status s="off" word={t('Loading…')} />;
  else if (!s.rs.length) body = <Quiet>{t('Nothing saved today.')}</Quiet>;
  else {
    body = s.rs.map((r) => (
      <Row key={r.id} title={APP.test(r.client) ? <span className="wu-app"><AppLogo id={r.client} />{receiptText(r)}</span> : receiptText(r)} value={r.undone ? t('{time}, undone', { time: r.time }) : r.time}
        sub={r.lines.length ? r.lines.map((l, i) => <span key={i} className="wu-line">{shownTitle(l)}</span>) : null}
        actions={r.undone ? null : <Btn sm aria-label={t('Undo: {text}', { text: receiptText(r) })} onClick={() => undoReceipt(r)}>{t('Undo')}</Btn>} />
    ));
  }
  return <Panel id="saves" title={t('Saves')}>{body}</Panel>;
}

function Tonight({ d }: { d: any }) {
  const rv = d.review || {};
  useEffect(() => setReview(rv.count), [rv.count]);
  // a review answer replaces the view's `review` and draws again
  const cx = useMemo(() => ({ commit: (r: unknown) => putSection('tonight', { ...(peekSection('tonight') as object), review: r }) }), []);
  const paused: { label: string }[] = rv.paused || [];
  const items = todayCards(rv, makers(cx)).map(chipped).map(item);
  const about = Number(rv.groups?.about_you) || 0; // the same count Needs you's About you queue holds
  const tidy = Number(rv.groups?.tidy) || 0; // filing suggestions: they wait in Needs you too, so "nothing needs you" would be false
  const toNeeds: 'primary' | 'ghost' = about + tidy > 0 ? 'primary' : 'ghost'; // the button leads when something waits
  return (
    <div className="wu">
      <Activity dep={d} />
      <Today d={d} />
      <div className="wu-cols">
      <Tile as="section" className="wu-wait" aria-labelledby="wu-five-h">
        <div className="wu-head"><h2 id="wu-five-h" className="t-title">{t('Today’s 5')}</h2></div>
        <QueueView items={items} compact heading={t('Waiting for you')} empty={about > 0
          ? <p className="wu-clear">{tn(about, 'One thing needs you.', '{n} things need you.')} {t('They are in Needs you.')}</p>
          : tidy > 0
            ? <p className="wu-clear"><span className="wu-em">{t('Nothing about you needs you today.')}</span> {tn(tidy, 'One tidy-up suggestion is waiting in Needs you.', '{n} tidy-up suggestions are waiting in Needs you.')}</p>
            : <p className="wu-clear"><span className="wu-em">{t('Done for today')}.</span> {t('Nothing else needs you. Keepfold saves and tidies the rest itself.')}</p>} />
        <div className="wu-acts">
          <Btn sm variant={toNeeds} onClick={() => show('review', true)}>{t('Open Needs you')}</Btn>
          {paused.length > 0 && <p className="wu-quiet t-raw">{t('Needs you stopped offering {list}; Status has Resume.', { list: paused.map((p) => p.label).join(', ') })}</p>}
        </div>
      </Tile>
      <Kept d={d} />
      <Saves dep={d} />
      <Night d={d} />
      {d.studies !== false && (
        <Panel id="tomorrow" title={t('Tomorrow')} note={dayWords(d.tomorrow_day)}>
          {d.tomorrow.length === 0 && <Quiet>{t('Nothing due tomorrow.')}</Quiet>}
          {d.tomorrow.map((x: any, i: number) => <Row key={i} title={x.title} value={x.subject} />)}
          {d.tomorrow.length > 0 && <Quiet>{tr('A 2-minute cold check tomorrow: ask any AI app {cmd}.', { cmd: <code>/keepfold review</code> })}</Quiet>}
        </Panel>
      )}
      </div>
    </div>
  );
}

export const screen: Screen = (d) => <Tonight d={d} />;
