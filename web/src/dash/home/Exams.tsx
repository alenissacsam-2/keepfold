import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Board } from '../../Board';
import { createStore, useStore } from '../../store';
import Button from '../../Button';
import { toast } from '../../feedback';
import { t, tn } from '../../i18n';
import { dapi } from '../api';
import { useLayer } from '../layers';
import { pollNow } from '../store';
import { useCtx } from './ctx';
import { DashRow, Empty, Foot, More } from './ui';
import { fmtDay, isDay } from './model';

/* eslint-disable @typescript-eslint/no-explicit-any */
const errText = (e: unknown) => (e as Error).message;

/* Needs a date or a result (`unsettled`): tests with no date, a passed date or no result yet, and plans
   past their deadline. The live app settles each in a click (POST /api/home/settle, through the core's
   own calls, so `keepfold undo` takes it back); the snapshot only lists. */
const WHY: Record<string, (d: string) => string> = {
  'no date': () => t('no date'),
  'date passed': (d) => t('date passed, {day}', { day: fmtDay(d) }),
  'result not out': (d) => t('result not out, taken {day}', { day: fmtDay(d) }),
  'plan past deadline': (d) => t('plan past its deadline, {day}', { day: fmtDay(d) }),
};
// [button, body, aria-label, said], per reason; a null body opens the inline date form
type Act = [string, Record<string, string> | null, string, string?];
const ACTS: Record<string, (n: string) => Act[]> = {
  'no date': (n) => [[t('Add date'), null, t('Add date for {name}', { name: n })]],
  'date passed': (n) => [[t('Taken'), { outcome: 'taken' }, t('Mark {name} taken', { name: n }), t('Saved: {name} taken.', { name: n })], [t('Passed'), { outcome: 'pass' }, t('Mark {name} passed', { name: n }), t('Saved: {name} passed.', { name: n })],
    [t('Failed'), { outcome: 'fail' }, t('Mark {name} failed', { name: n }), t('Saved: {name} failed.', { name: n })], [t('Not sure'), { outcome: 'unknown' }, t('Mark {name} as not sure', { name: n }), t('Saved: {name}, result unknown.', { name: n })]],
  'result not out': (n) => [[t('Passed'), { outcome: 'pass' }, t('Mark {name} passed', { name: n }), t('Saved: {name} passed.', { name: n })], [t('Failed'), { outcome: 'fail' }, t('Mark {name} failed', { name: n }), t('Saved: {name} failed.', { name: n })],
    [t('No result'), { outcome: 'unknown' }, t('Mark {name} as no result', { name: n }), t('Saved: {name}, result unknown.', { name: n })]],
  'plan past deadline': (n) => [[t('Done'), { plan: 'done' }, t('Mark {name} done', { name: n }), t('Saved: {name} done.', { name: n })], [t('New deadline'), null, t('Set a new deadline for {name}', { name: n })]],
};

// The open forms and what is typed in them live here, not in the board: a board that moves to the other row when the
// order of Home's groups changes is a new component, and its forms must not lose their text.
export const drafts = createStore({ dateOpen: false, what: '', when: '', kind: 'exam', settling: null as string | null, settleDate: {} as Record<string, string> });

// An open inline form is a layer on the shell's escape stack: Esc closes it and gives the focus back.
function SettleForm({ u, opener, done, scope }: { u: any; opener: HTMLElement | null; done: () => void; scope: string }) {
  const c = useCtx();
  const plan = u.kind === 'track';
  const when = useStore(drafts).settleDate[u.id] ?? '';
  const setWhen = (v: string) => drafts.set({ settleDate: { ...drafts.get().settleDate, [u.id]: v } });
  const [busy, setBusy] = useState(false);
  const close = useCallback(() => { done(); if (opener?.isConnected) opener.focus(); }, [done, opener]);
  useLayer(true, close);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const id = 'settle-' + scope + String(u.id).replace(/[^\w-]/g, '_');
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    if (!when) { toast.error(t('Pick a date.')); return; }
    const said = plan ? t('Saved: {title}, new deadline {day}.', { title: u.title, day: fmtDay(when) }) : t('Saved: {title} on {day}.', { title: u.title, day: fmtDay(when) });
    setBusy(true);
    try {
      await dapi('/api/home/settle', { id: u.id, date: when });
    } catch (err) { setBusy(false); toast.error(errText(err)); return; }
    toast(said);
    pollNow();
    done();
  }
  return (
    <form className="date-form" noValidate onSubmit={submit}>
      <div className="df-field">
        <label className="qc-label" htmlFor={id}>{plan ? t('New deadline') : t('Date')}</label>
        <input ref={ref} id={id} type="date" value={when} min={plan ? c.today : undefined} onChange={(e) => setWhen(e.target.value)} />
      </div>
      <div className="df-acts">
        <Button type="submit" variant="primary" aria-label={plan ? t('Save the deadline for {title}', { title: u.title }) : t('Save the date for {title}', { title: u.title })}>{t('Save')}</Button>
        <Button onClick={close}>{t('Cancel')}</Button>
      </div>
    </form>
  );
}

// scope: a second place that lists the same rows (Study) keeps its own open form and its own ids
export function SettleRow({ u, openKey, setOpen, scope = '' }: { u: any; openKey: string | null; setOpen: (k: string | null) => void; scope?: string }) {
  const live = useCtx().live; // the snapshot cannot write: it lists
  const [busy, setBusy] = useState(false);
  const openerRef = useRef<HTMLElement | null>(null);
  const key = scope + String(u.id);
  const acts = live ? (ACTS[u.why] || (() => []))(u.title) : [];
  async function run(body: Record<string, string>, said: string) {
    if (busy) return;
    setBusy(true);
    try {
      await dapi('/api/home/settle', { id: u.id, ...body });
    } catch (e) { setBusy(false); toast.error(errText(e)); return; }
    toast(said);
    pollNow(); // the row leaves from the next data load
  }
  return (
    <>
      <DashRow id={u.id} title={u.title} sub={(WHY[u.why] || (() => u.why))(u.date)} className="settle"
        right={acts.length > 0 && acts.map(([text, body, label, said]) => (
          <Button key={text} variant="quiet" aria-label={label} aria-disabled={busy || undefined}
            onClick={(e) => { if (body) return run(body, said!); openerRef.current = e.currentTarget; setOpen(key); }}>{text}</Button>
        ))} />
      {live && openKey === key && <SettleForm scope={scope} u={u} opener={openerRef.current} done={() => drafts.set({ settling: null, settleDate: { ...drafts.get().settleDate, [u.id]: '' } })} />}
    </>
  );
}

/* Add a date (POST /api/home/date, an assessment page as an AI app's keepfold_add makes it), and calendar
   events that look like exams, each added in a click. The open form keeps its text across a live update. */
function AddDate() {
  const c = useCtx();
  const { dateOpen: open, what, when, kind } = useStore(drafts);
  const setOpen = (v: boolean) => drafts.set({ dateOpen: v });
  const setWhat = (v: string) => drafts.set({ what: v }), setWhen = (v: string) => drafts.set({ when: v }), setKind = (v: string) => drafts.set({ kind: v });
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const [back, setBack] = useState(false);
  const close = useCallback(() => { setOpen(false); setBack(true); }, []);
  useLayer(open, close);
  useEffect(() => { if (open) field.current?.focus(); }, [open]);
  useEffect(() => { if (back && !open) { document.getElementById('date-open')?.focus(); setBack(false); } }, [back, open]);
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    try {
      const r = await dapi('/api/home/date', { what, when, kind });
      toast(t('Added: {title} on {day}.', { title: r.title, day: fmtDay(r.date) }));
      pollNow();
    } catch (err) { setBusy(false); toast.error(errText(err)); return; }
    setBusy(false);
    setWhat(''); setWhen(''); setKind('exam');
    close();
  }
  if (!open) return <Foot className="add-date"><Button variant="quiet" id="date-open" onClick={() => setOpen(true)}>{t('Add a date')}</Button></Foot>;
  return (
    <form className="date-form" noValidate onSubmit={submit}>
      <div className="df-field df-what">
        <label className="qc-label" htmlFor="date-what">{t('What')}</label>
        <input ref={field} id="date-what" type="text" required maxLength={120} placeholder={t('DSA exam')} autoComplete="off" value={what} onChange={(e) => setWhat(e.target.value)} />
      </div>
      <div className="df-field">
        <label className="qc-label" htmlFor="date-when">{t('When')}</label>
        <input id="date-when" type="date" required min={c.today} value={when} onChange={(e) => setWhen(e.target.value)} />
      </div>
      <div className="df-field">
        <label className="qc-label" htmlFor="date-kind">{t('Exam or deadline')}</label>
        <select id="date-kind" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="exam">{t('Exam')}</option>
          <option value="deadline">{t('Deadline')}</option>
        </select>
      </div>
      <div className="df-acts">
        <Button type="submit" variant="primary">{t('Add')}</Button>
        <Button onClick={close}>{t('Cancel')}</Button>
      </div>
    </form>
  );
}

function Suggestions() {
  const { home } = useCtx();
  const sug = (home.exam_suggestions || []) as any[];
  if (!sug.length) return null;
  return (
    <>
      <h3 className="feed-subj">{t('From your calendar')}</h3>
      {sug.map((s, i) => {
        const word = s.kind === 'deadline' ? 'deadline' : 'exam', label = word === 'deadline' ? t('deadline') : t('exam');
        return (
          <DashRow key={s.title + s.day + i} title={s.title} sub={fmtDay(s.day)}
            right={<Button aria-label={t('Add as {kind}: {title}', { kind: label, title: s.title })}
              onClick={async () => {
                try {
                  const r = await dapi('/api/home/date', { what: s.title, when: s.day, kind: word });
                  toast(t('Added: {title} on {day}.', { title: r.title, day: fmtDay(r.date) }));
                  pollNow();
                } catch (e) { toast.error(errText(e)); }
              }}>{t('Add as {kind}', { kind: label })}</Button>} />
        );
      })}
    </>
  );
}

export default function ExamsBoard() {
  const c = useCtx(), h = c.home;
  const settling = useStore(drafts).settling;
  const setSettling = (k: string | null) => drafts.set({ settling: k });
  const U = (h.unsettled || []) as any[];
  const exams = ((h.exams || (h.assessments || []).filter((a: any) => isDay(a.date))) as any[]).slice().sort((a, b) => a.days_left - b.days_left);
  const name = (a: any) => a.company || a.title || a.id;
  const rows = exams.map((a) => {
    const n = a.days_left, nm = name(a);
    // the kind only when the name does not say it already: "DSA exam", but "Google, interview"; an exam
    // is stored as kind test, so a name with exam or quiz says test too
    const said = a.kind === 'test' ? /\b(exam|test|quiz)/i.test(nm) : nm.toLowerCase().includes(String(a.kind).toLowerCase());
    const kind = a.kind && !said ? a.kind : null;
    return <DashRow key={a.id} id={a.id} title={[nm, kind].filter(Boolean).join(', ')} sub={fmtDay(a.date)} brainId={a.id} prompt={a.kind === 'deadline' ? null : `/keepfold mock ${a.id}`}
      right={<span className="kind">{n === 0 ? t('today') : tn(n, '{n} day left', '{n} days left')}</span>} />;
  });
  return (
    <Board id="b-exams" title={t('Exams and deadlines')}>
      {U.length > 0 && (
        <>
          <h3 className="feed-subj">{t('Needs a date or a result')}</h3>
          {U.slice(0, 4).map((u) => <SettleRow key={u.id} u={u} openKey={settling} setOpen={setSettling} />)}
          {U.length > 4 && <More n={U.length - 4} where="Study" section="study" />}
        </>
      )}
      {!rows.length && !U.length && <Empty>{t('Add an exam date. Tell any Claude chat about a test and its date.')}</Empty>}
      {rows.slice(0, 4)}
      {rows.length > 4 && <More n={rows.length - 4} where="Study" section="study" />}
      {c.live && <Suggestions />}
      {c.live && <AddDate />}
    </Board>
  );
}
