/* R15 Welcome guide (INVENTORY R15, S-4): a modal sheet, one screen at a time (D11 section 5). Every action is Setup's or Connect's own
   route and job; every state comes from /api/setup (`d`). It opens by itself once on a first run (never over another dialog), from
   Setup's "Show the welcome guide", and from #welcome (Home's Help link). Closing it (Finish, Skip, Esc, the corner button, a page
   opened from it) records welcome_done once. gone() closes it. The state is one store, as app.js's `wg`. */
import { Dialog } from '@base-ui/react/dialog';
import { Collapsible } from '@base-ui/react/collapsible';
import { Check, ChevronRight, X } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import { Lit, Panel, Button, Choices, ExtLink, Pre, Steps, StepText } from '../settings/ui';
import { StartButton } from '../StartButton';
import DialogSheet from '../DialogSheet';
import Mascot, { type MascotState } from '../Mascot';
import { Row as SettingsRow } from '../kit';
import { job, post, setEdition } from '../actions';
import { api, embedded } from '../api';
import { announce, confirmDialog, savePulse, toast } from '../feedback';
import { reduced, useMedia } from '../hooks';
import { t, tn, tr } from '../i18n';
import { jobLabel } from '../jobnames';
import { jobs, onJobEnd, useJobWait, type Job } from '../job';
import { route, show } from '../route';
import { app } from '../state';
import { AppLogo } from '../logos';
import EditionCards from './editions';
import { createStore, useStore } from '../store';
import { isToday } from './calls';
import { ClaudeSteps, Field, Filled, RESTART_DESKTOP, TextInput, planThenApply, shape } from './common';
import { Tick } from './history';
import { vaultJob } from './state';
import { where } from '../shell/nav';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type D = any;
const WG_N = 4, WG_POLL_MS = 3000, WG_OUT_MS = 110; // WG_OUT_MS: the exit keyframe's length in setup.css
type Tickd = { client: string; ts: string; n: number } | null;
type Wg = {
  step: number; d: D | null; open: boolean; done: boolean; mine: boolean; job: Job | null; at: number; path: string | null; picks: string[];
  edition: string | null; touched: boolean; answers: Record<string, string>; saved: boolean; embed: boolean; embedded: boolean; embedWait: boolean;
  after: (() => unknown) | null; unticked: string[]; running: string[]; later: string[]; restarted: string[]; cn: D | null; pickup: D | null;
  since: string | null; ticks: { a: Tickd; b: Tickd }; autostart: boolean | null; updates: boolean | null; dir: 1 | -1; pose: MascotState;
};
// mine: a job this guide started is running, from step `at` (only that step shows its line); after: what runs once that job ends well
// (screen 1 saves its answers after the vault is made); since, ticks: the last screen's start and the X-ray calls seen after it
export const wg = createStore<Wg>({
  step: 1, d: null, open: false, done: false, mine: false, job: null, at: 0, path: null, picks: [], edition: null, touched: false, answers: {},
  saved: false, embed: false, embedded: false, embedWait: false, after: null, unticked: [], running: [], later: [], restarted: [], cn: null, pickup: null,
  since: null, ticks: { a: null, b: null }, autostart: null, updates: null, dir: 1, pose: 'idle',
});
const S = () => wg.get();
let timer = 0, gen = 0, poseTimer = 0;

/** The mascot plays a pose once, then rests (still under reduced motion: the pose is static there). */
function play(pose: 'wake' | 'saving', ms: number) {
  clearTimeout(poseTimer);
  wg.set({ pose });
  poseTimer = window.setTimeout(() => wg.set({ pose: 'idle' }), ms);
}
const saving = () => play('saving', 900);

async function wgJob(start: () => Promise<unknown>) {
  wg.set({ mine: true, job: null, at: S().step });
  const r = await start();
  if (!r) wg.set({ mine: false, after: null }); // refused (an empty path, say): no job of the guide's
  return r;
}

// PLAN 13.1, screen 1: the six picks, and each follow-up box's question and example
const WG_PICKS: [string, string][] = [['student', t('I’m a student')], ['learning', t('Learning something new')], ['working', t('Working on something')],
  ['research', t('Researching')], ['goals', t('I have goals to reach')], ['remember', t('I want my AI apps to remember me')]];
const WG_ASK: Record<string, [string, string | null]> = {
  goals: [t('One goal, with a date if it has one'), t('Clear the GATE exam by Feb 2027')], student: [t('What are you studying?'), t('B.Tech biotech, 3rd year')],
  working: [t('What are you working on?'), null], learning: [t('What are you learning?'), null], research: [t('What are you researching?'), null],
  remember: [t('Tell Keepfold one thing about you'), t('Where you work or study, or what you are into')],
};
// at most two boxes, in the server's order (intent.FOLLOW); "remember" alone asks the one line
function wgAsks(d: D | null, picks: string[]): string[] {
  const a = (d ? (d.intent.follow as string[]) : []).filter((p) => picks.includes(p)).slice(0, 2);
  return a.length ? a : picks.length === 1 && picks[0] === 'remember' ? ['remember'] : [];
}
function wgPick(id: string) {
  const picks = S().picks;
  wg.set({ touched: true, picks: picks.includes(id) ? picks.filter((p) => p !== id) : [...picks, id] });
}
// the first question, asked once: the user's pick; else the answer already in the config; else mapped from the picks
function wgEdition(s: Wg): string | null {
  if (s.edition) return s.edition;
  if (s.d && s.d.edition && s.d.edition.asked) return s.d.edition.value;
  return !s.picks.length ? null : s.picks.includes('student') || s.picks.includes('learning') ? 'student' : 'personal';
}
const defaultPath = (d: D) => (d.vault.moved ? '' : d.vault.path || d.vault.default);
// screen 1's Next: the notes folder first (Setup's own job), then the picks and answers
function wgYouNext() {
  const s = S(), d = s.d;
  if (!d) return null;
  const answers = Object.fromEntries(wgAsks(d, s.picks).map((p) => [p, (s.answers[p] || '').trim()] as const).filter((x) => x[1]));
  const ed = wgEdition(s);
  const save = async () => {
    const r = await post('/api/setup/intent', { picks: s.picks, answers, ...(ed ? { edition: ed } : {}) });
    if (!r) return;
    if (ed) setEdition(ed);
    wg.set({ saved: true });
    saving();
    wgMove(1);
  };
  if (d.vault.done) return save();
  wg.set({ after: save });
  return wgJob(() => vaultJob(s.path ?? defaultPath(d)));
}
// the search model ticked on screen 1 (once Next saved it), when the guide runs no job of its own: a running job would refuse it
function wgEmbed() {
  const s = S();
  if (!s.saved || !s.embed || s.embedded || (s.d && s.d.embed.done)) return;
  if (jobs.get().view?.kind === 'running') { wg.set({ embedWait: true }); return; }
  wg.set({ embedded: true });
  void job('/api/setup/embed', {});
}
const wgConnected = (d: D) => d.connect.some((x: D) => x.connected);
const wgApply = (ids: string[], onward = false) => {
  const want = Object.fromEntries(ids.map((id) => [id, true]));
  // onward (screen 2's Connect and continue): once the apps are connected and none is open and waiting for a restart, the guide moves on
  const after = async () => { await wgLoad(); if (S().step === 2 && !S().running.length) wgMove(1); };
  return planThenApply(want, () => { if (onward) wg.set({ after }); return wgJob(() => job('/api/connect/apply', { want })); });
};
function wgProfileText(): string | null {
  const pack = S().cn && (S().cn.packs || []).find((p: D) => p.id === 'general');
  return (pack && pack.sizes[0] && pack.sizes[0].text) || null;
}
const wgHM = (ts: string) => { const t = new Date(ts); return `${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`; };
// first app: Claude Desktop when connected, else the first connected app; second app: another connected one; plain words when none is
function wgAB(d: D): [string, string, D, D] {
  const on = d.connect.filter((x: D) => x.connected);
  const a = on.find((x: D) => x.id === 'claude-desktop') || on[0], b = on.find((x: D) => x !== a);
  return [a ? a.label : t('your AI app'), b ? b.label : t('a second AI app'), a, b];
}
const WG_TRY: Record<string, string[]> = {
  any: [t('What do you know about me?'), t('Remember that I prefer short answers.'), t('What do you know about how I like answers?')],
  student: [t('Quiz me on one topic I am studying.'), t('Remember that I prefer short answers.'), t('What do you know about how I like answers?')],
  working: [t('What do you know about me?'), t('Remember that I like code reviews short and direct.'), t('What do you know about how I like code reviewed?')],
};

/* ---- the ticks: per AI app, its first X-ray call since the last screen opened (`since`); app B is the next app to call after app A ---- */
async function wgTicks() {
  let x: D;
  try { x = await api('/api/xray'); } catch { return; }
  const since = S().since || '';
  const seen = ((x.clients || []) as D[]).map((c) => {
    const calls = ((c.calls || []) as D[]).filter((k) => k.ts >= since); // newest first
    const k = calls[calls.length - 1];
    return k && { client: c.client as string, ts: k.ts as string, n: ((k.served || []) as D[]).reduce((s: number, b: D) => s + b.items.length, 0) };
  }).filter(Boolean).sort((p: D, q: D) => (p.ts < q.ts ? -1 : p.ts > q.ts ? 1 : 0)) as NonNullable<Tickd>[];
  const k = S().ticks;
  const a = k.a || seen[0] || null;
  const b = k.b || (a && seen.find((s) => s.client !== a.client)) || null;
  if (a === k.a && b === k.b) return;
  wg.set({ ticks: { a, b } });
}
function wgPoll() {
  clearTimeout(timer);
  const g = ++gen, s = S();
  if (!s.open || s.step !== WG_N || s.ticks.b || !s.d || !s.d.vault.done) return;
  void wgTicks().then(() => { if (g === gen && S().open && S().step === WG_N && !S().ticks.b) timer = window.setTimeout(wgPoll, WG_POLL_MS); });
}

/* ---- opening, loading, closing ---- */
function wgSet(d: D) {
  const s = S(), patch: Partial<Wg> = { d };
  if (!s.touched && d.intent) patch.picks = [...d.intent.picks]; // the stored picks, until the user picks
  const sw = d.switches;
  if (sw && s.autostart === null) patch.autostart = sw.autostart.asked ? sw.autostart.enabled : true; // D-11: ticked until chosen
  if (sw && s.updates === null) patch.updates = sw.update_check;
  wg.set(patch);
}
async function wgLoad() {
  try {
    const d = shape(await api('/api/setup'));
    wgSet(d);
    // screen 2: the connected apps still open (for Restart), or the web-chat profile when none is found (screen 4: none connected);
    // screen 3: an export already in Downloads
    const step = S().step;
    if (step === 2 && wgConnected(d)) wg.set({ running: ((await api('/api/connect/running')) as D).running || [] });
    if (d.vault.done && (step === 2 ? !d.connect.some((x: D) => x.detected || x.connected) : step === WG_N && !wgConnected(d))) wg.set({ cn: await api('/api/connect') });
    if (step === 3 && d.vault.done) wg.set({ pickup: await api('/api/import/pickup') });
  } catch { /* api() said why; the step keeps what it had */ }
}
export function openWelcome(at = 1, d?: D) {
  clearTimeout(timer);
  gen++;
  wg.set({ step: at, open: true, since: null, ticks: { a: null, b: null }, autostart: null, updates: null, dir: 1 });
  play('wake', 700);
  if (d) { wgSet(d); return null; }
  return wgLoad();
}
/** The sign-in box could not be applied (the server's answer is a bare error): say what failed and what to do, not the exception. */
async function setAutostart(enabled: boolean) {
  try { await api('/api/app/autostart', { enabled }); } catch {
    toast.error(t('Could not change whether Keepfold starts when you sign in. Nothing changed. Try again from the tray menu, or leave it as it is.'));
  }
}
// the two boxes, only as the user left them (D-11: nothing starts at login without a close or Finish with the box ticked)
function wgSwitches() {
  const s = S(), sw = s.d && s.d.switches;
  if (sw && sw.autostart.supported && (s.autostart !== sw.autostart.enabled || !sw.autostart.asked)) void setAutostart(!!s.autostart);
  if (sw && s.updates !== sw.update_check) void post('/api/app/update-check', { enabled: s.updates });
}
// Finish, Skip for now, Esc, the corner button, or a page opened from the guide: never by itself again, and the boxes as they stand
function wgClosed(record = true) {
  if (!S().open) return;
  if (record) wgSwitches();
  wg.set({ open: false });
  clearTimeout(timer);
  gen++; // a poll in flight stops there
  wgEmbed();
  if (record && !S().done) { wg.set({ done: true }); void post('/api/app/welcome', { welcome_done: true }); }
}
const wgClose = () => wgClosed();
function wgGo(s: string) { // a page from the guide: close it, then open the page
  wgClose();
  if (s === 'home') location.hash = '#home';
  else show(s, true);
}
// Finish: the sheet folds shut; closing applies the two boxes
// Finish ends the first run: the page behind it is Setup or Status (boot's landing), so the student lands on Home; a page they went to stays
function wgDone() {
  const here = route.get().current;
  wgClose();
  if (where.get().g === 'app' && (here === 'setup' || here === 'status')) location.hash = '#home';
}
function wgFinish() {
  if (reduced()) { wgDone(); return; }
  saving(); // the mascot saves, then the sheet folds shut
  window.setTimeout(wgDone, 350);
}
function wgMove(by: number) {
  const s = S(), step = Math.min(WG_N, Math.max(1, s.step + by));
  // a finished job's line belongs to the step that ran it; the X-ray's calls count from the first time the last screen shows
  wg.set({ step, dir: by >= 0 ? 1 : -1, ...(s.mine ? {} : { job: null }), ...(step === WG_N && !s.since ? { since: new Date().toISOString().slice(0, 19) + 'Z' } : {}) });
  void wgLoad(); // a step done elsewhere meanwhile shows Done
  if (step === WG_N) { wgEmbed(); wgPoll(); }
}
// the job that Next (screen 1: the notes folder) or Finish (the search model ticked) starts, if any
const wgStartsJob = (): boolean => {
  const s = S();
  return (s.step === 1 && !!s.d && !s.d.vault.done) || (s.step === WG_N && s.saved && s.embed && !s.embedded && !(s.d && s.d.embed.done));
};
const wgNext = () => {
  if (wgStartsJob() && jobs.get().view?.j.running) return; // the server runs one job at a time: the button says what it waits for
  return S().step === 1 ? wgYouNext() : S().step === WG_N ? wgFinish() : wgMove(1);
};

const failed = (j: Job) => { const r = j.result || {}; return !!j.error || (r.ok === false && !r.cancelled && !r.need); };
onJobEnd.push((j) => { // the guide's own job ended: the step reads the new state
  const s = S();
  if (s.mine) {
    wg.set({ mine: false, job: j, after: null });
    if (s.open) void wgLoad();
    if (!failed(j)) { s.after?.(); if (!s.after) saving(); }
  }
  if (S().embedWait && !S().mine) { wg.set({ embedWait: false }); wgEmbed(); }
});
jobs.sub(() => { const v = jobs.get().view; if (S().mine && v) wg.set({ job: v.j }); }); // its line in the dialog too

/* ---- the job this guide started: its line in the step, as the job line says it ---- */
function WgJob({ step }: { step: number }) {
  const { job: j, at } = useStore(wg);
  let text = '', bad = false;
  if (j && at === step) {
    const r = (j.result || {}) as { lines?: string[] };
    if (j.running) text = t('{name}… {line}', { name: jobLabel(j.name), line: j.line || '' });
    else if (failed(j)) { bad = true; text = (t('{name}: failed.', { name: jobLabel(j.name) }) + (j.error ? '' : ` ${(r.lines || [])[0] || ''}`)).trim(); } // j.error is the toast's: said once
    else text = t('{name}: done.', { name: jobLabel(j.name) });
  }
  return <p className={'wg-job' + (bad ? ' bad' : '')} id="wg-job" role="status">{text}</p>;
}
const Note = ({ children }: { children: ReactNode }) => <p className="pad soft">{children}</p>;
const Loading = () => <Note>{t('Loading…')}</Note>;

/* ---- screen 1 ---- */
function StepYou({ d }: { d: D }) {
  const s = useStore(wg);
  const now = wgEdition(s);
  const asks = wgAsks(d, s.picks), e = d.embed, sw = d.switches;
  const enter = (ev: React.KeyboardEvent) => { if (ev.key === 'Enter' && !ev.nativeEvent.isComposing) { ev.preventDefault(); void wgNext(); } };
  return (
    <>
      <div className="wg-sec">
        <EditionCards value={now ?? 'student'} onChange={(v) => wg.set({ edition: v })} />
      </div>
      <div className="wg-sec wg-keep">
        {sw && sw.autostart.supported && <Tick sw id="wg-autostart" checked={!!s.autostart} onChange={(on) => wg.set({ autostart: on })}
          label={(navigator.platform || '').startsWith('Win') /* not the label: S2 translates it */ ? t('Keep Keepfold running when you sign in to Windows') : t('Keep Keepfold running when you sign in')} />}
        {!e.done && <Tick id="wg-embed" checked={s.embed} onChange={(on) => wg.set({ embed: on })}
          label={t('Also download the search model ({size}, from {source}). It lets AI apps find notes by meaning. It downloads in the background.', { size: e.size, source: e.source })} />}
        {d.vault.done ? (
          <p className="wg-ok"><Filled />{' '}{tr('Your notes are in {path}', { path: <span className="mono">{d.vault.path}</span> })}</p>
        ) : !d.vault.moved && (
          <p className="wg-ok">{tr('Your notes go to {path}', { path: <span className="mono">{s.path ?? defaultPath(d)}</span> })}</p>
        )}
        {d.disk && <p className="wg-ok" role="note">{d.disk.label}: {d.disk.value}. {d.disk.detail}</p> /* the server's words (Status's disk row); a warning, never a block */}
      </div>
      <Collapsible.Root className="wg-more" defaultOpen={!!d.vault.moved /* a folder that is gone must be seen */}>
        <Collapsible.Trigger className="wg-more-t">
          <ChevronRight className="wg-chev" size={16} strokeWidth={1.8} aria-hidden="true" />
          {t('More choices')}
        </Collapsible.Trigger>
        <Collapsible.Panel className="wg-more-p">
          <div className="wg-more-in">
            <div className="wg-sec">
              <p className="help" id="wg-pick-q">{t('Pick any that fit')}</p>
              <Choices kind="many" id="wg-picks" label={t('What brings you to Keepfold?')} value={s.picks} onToggle={(v) => wgPick(v)} options={WG_PICKS.map(([value, label]) => ({ value, label }))} />
            </div>
            {asks.map((p) => {
              const [q, eg] = WG_ASK[p];
              return (
                <div className="wg-ask" key={p}><div className="wg-ask-in"><Field id={`wg-a-${p}`} label={q}>
                  <TextInput id={`wg-a-${p}`} value={s.answers[p] || ''} placeholder={eg ?? undefined} maxLength={300} spellCheck onKeyDown={enter}
                    onChange={(ev) => wg.set({ answers: { ...S().answers, [p]: ev.target.value } })} />
                </Field></div></div>
              );
            })}
            {asks.length > 0 && <p className="help">{t('(more questions later, on Home)')}</p>}
            {!d.vault.done && (
              <Field id="wg-path" label={t('Notes folder')} help={<>{d.vault.moved && <>{t('Keepfold used {path}, which is not there any more. Type the folder’s new location, or a new folder to start an empty notes folder.', { path: d.vault.path })}<br /></>}{t('Keepfold adds its own folders and a history there, and never changes notes you already have.')}</>}>
                <TextInput id="wg-path" value={s.path ?? defaultPath(d)} placeholder={d.vault.moved ? t('The folder’s new location') : undefined} onKeyDown={enter} onChange={(ev) => wg.set({ path: ev.target.value })} />
              </Field>
            )}
            <div className="wg-sec">
              {sw && <Tick sw id="wg-updates" checked={!!s.updates} onChange={(on) => wg.set({ updates: on })} label={t('Check github.com for new Keepfold versions (it sends nothing about you).')} />}
            </div>
          </div>
        </Collapsible.Panel>
      </Collapsible.Root>
      <WgJob step={1} />
    </>
  );
}

/* ---- screen 2 ---- */
/** "Connect and continue": it connects the ticked apps, then moves on unless one needs a restart. On a phone it is pinned in the sheet's foot (WelcomeDialog), else under the card. */
function ConnectButton({ d, todo, pin }: { d: D; todo: D[]; pin?: boolean }) {
  return (
    <StartButton variant={todo.length ? 'primary' : 'secondary'} id="wg-connect" className={pin ? 'wg-connect-pin' : undefined} disabled={!todo.length || !d.vault.done} onClick={() => wgApply(todo.map((x) => x.id), true)}>
      {t('Connect and continue')}
    </StartButton>
  );
}
/** The apps still to connect: found here, not connected, and still ticked. */
const wgTodo = (d: D, unticked: string[]): D[] => d.connect.filter((x: D) => (x.detected || x.connected) && !x.connected && !unticked.includes(x.id));
function RestartRow({ x }: { x: D }) {
  const s = useStore(wg);
  const restarted = s.restarted.includes(x.id), open = s.running.includes(x.id), later = s.later.includes(x.id);
  const line = restarted ? t('{name} restarted.', { name: x.label }) : !open ? t('Connected.') : later ? (x.id === 'claude-desktop' ? RESTART_DESKTOP : t('Restart it after connecting it.')) : t('{name} is open. It needs to restart to see Keepfold.', { name: x.label });
  const done = restarted || !open || later;
  const go = () => confirmDialog({
    title: t('Restart {name}?', { name: x.label }), ok: t('Restart'),
    body: <p className="soft">{t('{name} closes and opens again, so it sees Keepfold. {extra}', { name: x.label, extra: x.id === 'claude-desktop' ? t('Any chat or task running in it stops.') : t('Save your work in it first.') })}</p>,
    run: () => { wg.set({ after: () => wg.set({ restarted: [...S().restarted, x.id] }) }); return wgJob(() => job('/api/connect/restart', { id: x.id })); },
  });
  return (
    <SettingsRow label={<span className="cn-name"><AppLogo id={x.id} /><span data-user-content>{x.label}</span></span>} detail={line} actions={done ? <span className="wg-conn"><Filled />{t('Connected')}</span>
      : <><StartButton onClick={go}>{t('Restart {name}', { name: x.label })}</StartButton><Button variant="quiet" onClick={() => wg.set({ later: [...S().later, x.id] })}>{t('I’ll do it')}</Button></>} />
  );
}
/** S8: what Claude may read over MCP. Every scope starts ticked (the default profile is "all"); a change saves at once through /api/profiles, as Connect's profile table does. All ticked is stored as "all". */
const WG_SCOPES: [string, string][] = [
  ['core', t('Your pinned lines')], ['projects', t('Your project pages')], ['learning', t('Study notes and the teaching contract')],
  ['coding', t('Your preferences for coding')], ['communication', t('Your preferences for how it writes to you')], ['environment', t('Your preferences about your tools and setup')],
  ['career', t('Your preferences about your career')], ['personal', t('Your profile, goals, journal, people and past chats')],
];
function ClaudeScopes({ d }: { d: D }) {
  const p = d.profiles, mine = p && (p.profiles as D[]).find((x) => x.match === 'claude');
  const [on, setOn] = useState<string[] | null>(null);
  if (!p || !d.vault.done) return null;
  const all = WG_SCOPES.map(([k]) => k);
  const cur: string[] = on ?? (!mine || mine.scopes.includes('all') ? all : mine.scopes);
  const change = async (k: string, tick: boolean) => {
    const next = all.filter((x) => (x === k ? tick : cur.includes(x)));
    const scopes = next.length === all.length ? ['all'] : next;
    const rule = { ...(mine ?? { match: 'claude' }), scopes };
    const profiles = mine ? (p.profiles as D[]).map((x) => (x === mine ? rule : x)) : [...p.profiles, rule];
    setOn(next);
    if (!(await post('/api/profiles', { ...p, profiles }))) setOn(cur);
  };
  return (
    <Panel level={3} id="wg-scopes" title={t('What may Claude read?')} note={cur.length === all.length ? t('everything except private') : t('{n} of {total} kinds', { n: cur.length, total: all.length })}>
      <p className="help pad">{t('Claude can read all of these now. Leave them as they are, or untick what you do not want it to read. Private pages are never shared. You can change this later under Connect AI apps, Advanced.')}</p>
      {WG_SCOPES.map(([k, label]) => <Tick key={k} id={`wg-scope-${k}`} label={label} checked={cur.includes(k)} onChange={(v) => void change(k, v)} />)}
    </Panel>
  );
}
function StepConnect({ d, pin }: { d: D; pin: boolean }) {
  const s = useStore(wg);
  const apps: D[] = d.connect.filter((x: D) => x.detected || x.connected);
  const profile = wgProfileText();
  const copy = profile ? (
    <div className="pad"><p className="wg-q">{t('Using ChatGPT or Gemini in a browser?')}</p><p className="soft">{t('Paste this at the start of a ChatGPT chat or into its custom instructions.')}</p>
      <Pre text={profile} fail={t('Copy failed; the same text is on Connect AI apps, under Context packs.')} /></div>
  ) : null;
  if (!apps.length) {
    return (
      <>
        <SettingsRow label={t('No AI app found yet')} detail={t('Open one you use once, then Check again.')} actions={<Button onClick={() => void wgLoad()}>{t('Check again')}</Button>} />
        {copy}<WgJob step={2} />
      </>
    );
  }
  const todo = apps.filter((x) => !x.connected && !s.unticked.includes(x.id));
  return (
    <>
      <Panel level={3} className="wg-found" title={t('Found on this computer')} note={tn(apps.length, '{n} app', '{n} apps')}>
        {apps.map((x) => x.connected ? <RestartRow key={x.id} x={x} /> : (
          <Tick key={x.id} id={`wg-cb-${x.id}`} label={<span className="cn-name"><AppLogo id={x.id} /><span data-user-content>{x.label}</span></span>} detail={t('Found on this computer; not connected.')} checked={!s.unticked.includes(x.id)}
            onChange={(on) => wg.set({ unticked: on ? S().unticked.filter((y) => y !== x.id) : [...S().unticked, x.id] })} />
        ))}
      </Panel>
      <p className="help wg-later">{t('Use ChatGPT or Gemini in a browser? You can paste a short card about you into them later, from Connect.')}</p>
      
      <ClaudeSteps d={d} /><ClaudeScopes d={d} /><WgJob step={2} />
    </>
  );
}

/* ---- screen 3 ---- */
function StepHistory({ d }: { d: D }) {
  const { pickup } = useStore(wg);
  const f = pickup && pickup.found;
  if (f) {
    return <><SettingsRow label={t('{name} export in Downloads', { name: f.name })} value={f.day} detail={f.file} actions={<StartButton variant="primary" aria-label={t('Add {file}', { file: f.file })} onClick={() => { void wgJob(() => job('/api/import/pickup/add', { path: f.path })); saving(); }}>{t('Add')}</StartButton>} /><WgJob step={3} /></>;
  }
  const g = d.guides;
  return (
    <>
      <div className="pad inline">
        <ExtLink href={g.chatgpt.link} name={t('Get my ChatGPT chats, opens a website')}>{t('Get my ChatGPT chats')}</ExtLink>
        <ExtLink href={g.claude.link} name={t('Get my Claude chats, opens a website')}>{t('Get my Claude chats')}</ExtLink>
        <ExtLink href={g.gemini.link} name={t('Get my Google data, opens a website')}>{t('Get my Google data')}</ExtLink>
      </div>
      <p className="help">{t('We will watch your Downloads folder and offer it on Home when it lands. You can close this.')}</p>
      <WgJob step={3} />
    </>
  );
}

/* ---- screen 4 ---- */
/** A call that has landed: said in one line, the save pulse once and the line announced after it. The dot is the new-today dot only when the call was today; else the ink glyph. */
function Landed({ text, ts }: { text: string; ts: string }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { savePulse(ref.current); announce(text); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="wgp-ok" ref={ref}>{isToday(ts) ? <Lit>{text}</Lit> : <><Filled />{text}</>}</div>;
}
function StepTry({ d }: { d: D }) {
  const s = useStore(wg), k = s.ticks;
  const [A, B, a, b] = wgAB(d);
  const up = (x: string) => x.charAt(0).toUpperCase() + x.slice(1); // the plain fallbacks (your AI app) start a line
  const where = [t('{app}, a new chat', { app: up(A) }), up(A), t('{app}, a new chat', { app: up(B) })];
  const said = [k.a && tn(k.a.n, '{client} asked Keepfold about you at {time} and got {n} line.', '{client} asked Keepfold about you at {time} and got {n} lines.', { client: k.a.client, time: wgHM(k.a.ts) }), null,
    k.b && tn(k.b.n, '{client} asked Keepfold and got {n} line. A second app knows you.', '{client} asked Keepfold and got {n} lines. A second app knows you.', { client: k.b.client })];
  const prompts = WG_TRY[s.picks[0]] || WG_TRY.any;
  const row = (i: number) => (
    <div className="wgp" key={i}>
      <div className="wgp-head"><span className="soft">{where[i]}</span>{said[i] && <Landed text={said[i]!} ts={i === 0 ? k.a!.ts : k.b!.ts} />}</div>
      <Pre text={prompts[i]} fail={t('Copy failed; select the prompt and copy it.')} />
    </div>
  );
  const profile = wgProfileText();
  return (
    <>
      {k.b && <p className="pad wg-ok"><Filled />{' '}{tr('A second app already knows you. Your notes: {open} Everything else is in Setup.', { open: <Button variant="quiet" onClick={() => post('/api/open', { what: 'folder' })}>{t('Open folder')}</Button> })}</p>}
      {row(0)}
      {k.a && <div className="pad"><Button variant="quiet" onClick={() => wgGo('xray')}>{t('Show what {client} got', { client: k.a.client })}</Button></div>}
      {row(1)}{row(2)}
      {a && !b && d.connect.some((x: D) => x.detected && !x.connected) && (
        <div className="pad inline">{d.connect.filter((x: D) => x.detected && !x.connected).map((x: D) => <StartButton key={x.id} disabled={!d.vault.done} onClick={() => wgApply([x.id])}>{t('Connect {name}', { name: x.label })}</StartButton>)}</div>
      )}
      {!a && profile && <div className="pad"><p className="wg-q">{t('Using ChatGPT or Gemini in a browser?')}</p><p className="soft">{t('Paste this at the start of a ChatGPT chat or into its custom instructions.')}</p><Pre text={profile} fail={t('Copy failed; the same text is on Connect AI apps, under Context packs.')} /></div>}
      <p className="help">{t('Keepfold cannot see the chat’s text, only its own calls: a tick means the app called Keepfold and was served these lines.')}</p>
      <ClaudeSteps d={d} />
      <WgJob step={4} />
    </>
  );
}

const TITLES = [t('What will you use Keepfold for?'), t('Connect your AI apps'), t('Bring in what you already have'), t('Try it: three prompts')];
const LEADS = [t('Keepfold is one memory that all your AI apps share. It lives in a folder on this computer, and you own it. Only what an app you connect asks for leaves it.'),
  t('Keepfold found these. Pick the ones you want to know you.'), t('This gives Keepfold your past. It can wait.')];

/** A GET that never raises the app-gone banner: the answer counts only as an object, else it throws and the caller stays quiet (a non-200 throws in api()). */
async function probe<R>(path: string): Promise<R> {
  const j = await api<R>(path, undefined, false, true);
  if (!j || typeof j !== 'object') throw new Error('no usable answer');
  return j;
}

/** The step's one primary action takes focus: Connect while apps wait to be connected, else Next. */
function focusAction() {
  const c = document.getElementById('wg-connect') as HTMLButtonElement | null;
  (c && !c.disabled ? c : document.getElementById('wg-next'))?.focus();
}

/* by itself on a first run, never over another open dialog (a confirm, the egress sheet): once that one closes. The hash #welcome opens it now. */
function useAutoOpen() {
  useEffect(() => {
    if (embedded() || where.get().g !== 'app') return; // a first run opens it from the app group, as before (a Home load is not that)
    if (location.hash === '#welcome') void openWelcome(1);
    const auto = (dd?: D) => {
      const wait = window.setInterval(() => {
        if (document.querySelector('.dialog, #egress')) return;
        clearInterval(wait);
        if (!S().open && !S().done) void openWelcome(1, dd);
      }, 250);
    };
    // only an explicit welcome_done === false from a 200 JSON reply opens it; an error, a 404 (an older app), a missing or non-boolean field stays closed and silent
    probe<{ welcome_done?: boolean; vault?: boolean }>('/api/app/welcome').then((w) => {
      if (typeof w.welcome_done !== 'boolean' || w.welcome_done || S().open) { wg.set({ done: w.welcome_done === true }); return null; }
      if (!w.vault) return auto();
      return probe('/api/setup').then((raw: D) => { const sd = shape(raw); if (!S().open && sd.vault && !(sd.connect_skipped || wgConnected(sd))) auto(sd); });
    }).catch(() => {});
  }, []);
}

/* scroll fades: a 24 px fade at an edge that has more to scroll (the body's top and bottom), read from the scroll position */
function useScrollFades(body: RefObject<HTMLDivElement | null>, deps: unknown[]) {
  useEffect(() => {
    const el = body.current?.parentElement, inner = body.current;
    if (!el || !inner) return;
    const fade = () => {
      el.toggleAttribute('data-fade-t', el.scrollTop > 2);
      el.toggleAttribute('data-fade-b', el.scrollTop + el.clientHeight < el.scrollHeight - 2);
    };
    fade();
    el.addEventListener('scroll', fade, { passive: true });
    const ro = new ResizeObserver(fade);
    ro.observe(el);
    ro.observe(inner);
    return () => { el.removeEventListener('scroll', fade); ro.disconnect(); };
  }, deps);
}

export default function WelcomeDialog() {
  const s = useStore(wg), gone = useStore(app).gone;
  const waitFor = useJobWait(), wgWait = waitFor && wgStartsJob() ? waitFor : null; // Next/Finish waits while a job it would start runs
  const narrow = useMedia('(max-width: 599.98px)');
  const body = useRef<HTMLDivElement>(null);
  const { step, d } = s;
  // two phases: the old screen fades out, then the new one fades in (.wg-slide). Under reduced motion or keys the screen just swaps.
  const [shown, setShown] = useState(step), [leaving, setLeaving] = useState(false);
  useEffect(() => {
    if (step === shown) return;
    if (!s.open || reduced() || document.documentElement.dataset.input === 'key') { setShown(step); return; }
    setLeaving(true);
    const id = window.setTimeout(() => { setShown(step); setLeaving(false); }, WG_OUT_MS);
    return () => clearTimeout(id);
  }, [step, s.open]); // eslint-disable-line react-hooks/exhaustive-deps
  useAutoOpen();
  useEffect(() => { // gone() closes the guide; nothing is recorded, the app is not answering
    if (gone && S().open) { wg.set({ open: false }); clearTimeout(timer); gen++; }
  }, [gone]);
  // after a step change focus goes to Next, as on open (a Back that just hid, or a control the old screen held, loses it)
  useEffect(() => {
    const a = document.activeElement;
    if (s.open && (a === document.body || (a && body.current?.contains(a)) || (a as HTMLElement | null)?.id === 'wg-back')) focusAction();
  }, [step]);
  useScrollFades(body, [s.open, step, d]);
  const done = [!!d && d.vault.done, !!d && wgConnected(d), !!d && Object.values(d.imports).some((x) => (x as D).count), !!s.ticks.b][step - 1];
  const noApps = step === 2 && !!d && !d.connect.some((x: D) => x.detected || x.connected); // "Keepfold found these" needs something found
  const lead = step === 4 ? (d ? t('Two prompts in {a}, then one in {b}.', { a: wgAB(d)[0], b: wgAB(d)[1] }) : '') : noApps ? t('Keepfold looks for the AI apps on this computer.') : LEADS[step - 1];
  const connectPending = step === 2 && d && d.connect.some((x: D) => (x.detected || x.connected) && !x.connected);
  // Connect and continue is step 2's one primary while an app is ticked; with none ticked Next leads
  const connecting = !!connectPending && wgTodo(d, s.unticked).length > 0;
  const pin = !!connectPending && narrow; // on a phone the restart note and Connect are pinned in the foot
  const label = t('Step {n} of {total}', { n: step, total: WG_N });
  // a transient pose (wake, saving) wins; at rest each step has its own: curious (scanning eyes) on 1, listening on 2, happy once step 3 saved or the call landed
  const mascot: MascotState = s.pose !== 'idle' ? s.pose : (['recall', 'idle', 'saving', s.ticks.b ? 'saving' : 'idle'] as const)[step - 1];
  return (
    <DialogSheet open={s.open} onClose={wgClose} id="welcome" wide keepOnBackdrop title={<><Mascot state={mascot} size={79} force={step === 2 ? { listen: true } : undefined} /><span>{TITLES[step - 1]}</span></>} titleId="wg-title" initialFocus={() => document.getElementById('wg-title')}
      head={
        <div className="wg-head">
          <div className="wg-top">
            <StepText label={label} current />
            {done && step > 1 && <span className="wg-done" id="wg-state"><Check size={14} strokeWidth={2} aria-hidden="true" />{t('Done')}</span>}
            <button id="wg-x" type="button" className="k-btn wg-x" data-variant="ghost" aria-label={t('Close the welcome guide')} onClick={wgClose}><X size={20} strokeWidth={1.75} aria-hidden="true" /></button>
          </div>
          <Steps id="wg-bar" done={step} total={WG_N} label={label} name={t('Welcome guide progress')} text={false} />
        </div>
      }
      footer={
        <>
          {pin && <p className="wg-restart">{t('Each app restarts once so it can see Keepfold.')}</p>}
          {pin && <ConnectButton pin d={d} todo={wgTodo(d, s.unticked)} />}
          {step < WG_N && <Button variant="quiet" id="wg-skip" data-nodone="" onClick={wgClose} className="wg-skip">{t('Skip for now')}</Button>}
          <Button id="wg-back" data-nodone="" hidden={step === 1} onClick={() => wgMove(-1)}>{t('Back')}</Button>
          {/* aria-disabled, not disabled: a disabled button would drop keyboard focus when its own job starts */}
          <Button id="wg-next" data-nodone="" variant="primary" hidden={connecting} aria-disabled={wgWait ? true : undefined} onClick={wgNext}>
            {wgWait ? t('Waiting for {job}', { job: jobLabel(wgWait) }) : step === WG_N ? t('Finish') : t('Next')}
          </Button>
          {connectPending && !pin && <ConnectButton d={d} todo={wgTodo(d, s.unticked)} />}
        </>
      }>
      <div className="wg-body" id="wg-body" ref={body}>
        <div className="wg-slide" key={shown} data-dir={s.dir > 0 ? 'f' : 'b'} data-out={leaving ? '' : undefined} inert={leaving || undefined}>
          <Dialog.Description render={<p />} id="wg-desc" className="wg-lead">{lead}</Dialog.Description>
          {shown === 1 && <p className="wg-lead"><Button variant="quiet" id="wg-told" onClick={() => wgGo('xray')}>{t('See every line an app was told')}</Button></p>}
          {!d ? <Loading /> : shown === 1 ? <StepYou d={d} /> : shown === 2 ? <StepConnect d={d} pin={pin} /> : shown === 3 ? <StepHistory d={d} /> : <StepTry d={d} />}
        </div>
      </div>
    </DialogSheet>
  );
}
