import { Collapsible } from '@base-ui/react/collapsible';
import { ChevronRight } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { State, Row as SettingsRow } from '../kit';
import { Panel, Empty, LifeChip, type Life, Button, CopyButton, ExtLink, PageLink, Details } from '../settings/ui';
import { job, post } from '../actions';
import { api } from '../api';
import { toast } from '../feedback';
import { LastAction } from '../lastaction';
import { loadSection } from '../lifecycle';
import DateLabel from '../DateLabel';
import { jobLabel } from '../jobnames';
import { jobWord, jobWordText, jobs, onJobEnd, type Job } from '../job';
import { show } from '../route';
import { t, tn, tr } from '../i18n';
import { daysAgo } from '../time';
import { app, biz, EDITIONS } from '../state';
import { createStore, useStore } from '../store';
import WhatsNew, { type News } from './news';
import Updates, { type U } from './updates';

/* R11 Status (INVENTORY R11, S-3): This computer, Edition, Past AI chats, Quick capture, Updates,
   Where Keepfold connects, Something not working?. Rows are SettingsRow. The first answer's landing
   choice is the shell's (route.ts). */
type Row = {
  id?: string; label: string; state: 'ok' | 'warn' | 'off' | 'bad'; word?: string; value?: string; detail?: string; at?: string;
  login_hint?: boolean; count?: number; import?: string[]; resume?: string; fix?: { post: string; label: string };
  install?: { label: string; license?: string }; page?: string; action?: { label: string; go: string; at?: string };
};
type Data = {
  rows?: Row[]; pages?: Record<string, number>; first_run?: boolean; chat_import?: boolean; update?: U; issue_url?: string; connects?: string[];
  whats_new?: { show?: News[]; current?: News | null };
};

const LOGIN_HINT = t('New history comes in only while Keepfold runs. Start the receiver at login to keep it going in the background.');
const COPY_KEY = (navigator.platform || '').startsWith('Mac') ? 'Cmd+C' : 'Ctrl+C';
const pad2 = (n: number) => String(n).padStart(2, '0');

// Start at login's job name says it ended: the toast was app.js finish()'s
onJobEnd.push((j) => {
  if (j.name === 'Start at login' && !j.error) toast.ok(t('The receiver now starts at login.'));
});

// a link that names a row of the other page: that page may not be drawn yet, so look for the row for about a second, then bring it into view
function reveal(id: string) {
  let n = 0;
  const look = () => {
    const el = document.getElementById(id);
    if (el) el.scrollIntoView({ block: 'center' });
    else if (++n < 60) requestAnimationFrame(look);
  };
  setTimeout(look, 120);
}

const needs = (r: Row) => r.state === 'warn' || r.state === 'bad';

/* Rows that need you come first and stay open; the ones that are working fold under one line, still in the page (keepMounted) so a
   screen reader and a find-in-page reach them. */
function Computer({ rows, hm, at }: { rows: Row[]; hm: string; at: string }) {
  // at most one primary on the board: the first Check or Failed row's first fix
  const lead = rows.findIndex((r) => needs(r) && (r.import?.length || r.login_hint || r.resume || r.fix || r.install));
  const todo = rows.flatMap((r, i) => (needs(r) ? [{ r, i }] : [])), fine = rows.flatMap((r, i) => (needs(r) ? [] : [{ r, i }]));
  const draw = ({ r, i }: { r: Row; i: number }) => {
        let first = i === lead;
        const v = () => (first ? ((first = false), 'primary' as const) : 'secondary' as const);
        const fill = (t?: string) => (r.at ? String(t ?? '').replace('{ago}', daysAgo(r.at)) : (t ?? ''));
        const val = r.value ?? '';
        return (
          <SettingsRow key={r.id ?? i} id={r.id ? `row-${r.id}` : undefined} state={<State s={r.state} word={r.word} />}
            label={r.label} value={fill(val)} time={r.at ? new Date(r.at).toLocaleString() : undefined}
            detail={r.detail || r.login_hint ? <>{r.detail && <span className="block">{fill(r.detail)}</span>}{r.login_hint && <span className="block">{LOGIN_HINT}</span>}</> : undefined}
            actions={<>
              {r.count != null && <span className="count">{tn(Number(r.count), '{n} note', '{n} notes')}</span>}
              {r.import && r.import.length > 0 && <Button variant={v()} onClick={() => job('/api/browse/import', { sources: r.import, from: 'browse' })}>{t('Import new history now')}</Button>}
              {r.login_hint && <Button variant={v()} onClick={() => job('/api/browse/login', { on: true })}>{t('Start at login')}</Button>}
              {r.resume && (
                <Button variant={v()} aria-label={t('Resume: {value}', { value: val })} onClick={async () => {
                  if (await post('/api/review/resume', { producer: r.resume })) { toast.ok(t('Resumed: Needs you offers these cards again.')); void loadSection('status'); }
                }}>{t('Resume')}</Button>
              )}
              {r.fix && (
                <Button variant={v()} aria-label={`${r.fix.label}: ${val}`} onClick={async () => {
                  const d = await post<{ say?: string }>(r.fix!.post, {});
                  if (d) { toast.ok(d.say ?? ''); void loadSection('status', true); }
                }}>{r.fix.label}</Button>
              )}
              {r.install && <Button variant={v()} onClick={() => job('/api/setup/git', { from: 'status' })}>{r.install.label}</Button>}
              {r.install && <ExtLink href={r.install.license}>{t('License')}</ExtLink>}
              {r.page && <ExtLink href={r.page}>{t('Get Git')}</ExtLink>}
              {r.action && (r.action.at
                ? <PageLink to={r.action.go} after={() => reveal(r.action!.at!)}>{r.action.label}</PageLink>
                : <Button onClick={() => show(r.action!.go, true)}>{r.action.label}</Button>)}
            </>} />
        );
  };
  return (
    <Panel title={t('This computer')} id="computer"
      note={tr('Checked {when}', { when: <DateLabel ts={at} words={hm} /> })}
      action={<Button variant="quiet" onClick={() => loadSection('status', true)}>{t('Check again')}</Button>}>
      {rows.length === 0 && <p className="pad soft">{t('Nothing to check yet. Check again in a moment.')}</p>}
      {todo.map(draw)}
      {fine.length > 0 && (
        <Collapsible.Root className="st-fine">
          <Collapsible.Trigger className="st-more">
            <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
            {tn(fine.length, '{n} check is working', '{n} checks are working')}
          </Collapsible.Trigger>
          <Collapsible.Panel keepMounted>{fine.map(draw)}</Collapsible.Panel>
        </Collapsible.Root>
      )}
    </Panel>
  );
}

/* Pages by kind: how many pages of each kind the notes folder holds, counts only (no page text). Kinds with no pages are left out. */
const KIND_NAME = (): Record<string, string> => ({
  concept: t('Concepts'), area: t('Areas'), domain: t('Domains'), mistake: t('Mistakes'), problem: t('Problems'),
  assessment: t('Assessments'), application: t('Applications'), track: t('Study tracks'), session: t('Study sessions'),
  me: t('About you'), resource: t('Resources'), note: t('Notes'), project: t('Projects'), decision: t('Decisions'),
  journal: t('Journal'), loop: t('Open loops'), person: t('People'), browse: t('Browsing days'), rollup: t('Summaries'),
});
function Pages({ pages }: { pages: Record<string, number> }) {
  const names = KIND_NAME();
  const rows = Object.entries(pages).filter(([k, n]) => n > 0 && names[k]).sort((a, b) => b[1] - a[1]);
  if (!rows.length) return null;
  const total = rows.reduce((s, [, n]) => s + n, 0);
  return (
    <Panel title={t('Pages by kind')} id="pages" note={total.toLocaleString()}>
      {rows.map(([k, n]) => (
        <SettingsRow key={k} id={`pages-${k}`} label={names[k]} value={n.toLocaleString()} />
      ))}
    </Panel>
  );
}

/* Imports, clips and chats (parity #1): one lifecycle chip and one sentence for each, from what the server already reports: the
   job that runs now or ran last (/api/job) and the browsing-history row of this screen. The server reports no queue and no
   per-item index state, so Queued and Searchable now are in the chip's vocabulary but not yet drawn. */
const WORK = /import|chat|clip|moving site pages|processing browsing/i;
const lastWork = createStore({ j: null as Job | null });
onJobEnd.push((j) => { if (WORK.test(j.name)) lastWork.set({ j }); });
const firstLine = (t?: string | null) => (t ?? '').split('\n')[0].trim();
function lifeOf(j: Job): [Life, string] {
  if (j.running) return ['forming', j.line ? firstLine(j.line) : t('{name} is under way.', { name: jobLabel(j.name) })];
  const w = jobWord(j);
  if (w === 'done') return ['done', t('{name} finished.', { name: jobLabel(j.name) })];
  if (w === 'failed') return ['failed', firstLine(j.error) || t('{name} did not finish. Check again, then copy the details under Something not working?', { name: jobLabel(j.name) })];
  if (w === 'cancelled') return ['delayed', t('{name} was cancelled. Nothing was changed; run it again any time.', { name: jobLabel(j.name) })];
  return ['delayed', `${jobLabel(j.name)} ${jobWordText(w)}.`];
}
function Work({ rows }: { rows: Row[] }) {
  const live = useStore(jobs).view?.j;
  const last = useStore(lastWork).j;
  const j = live && WORK.test(live.name) ? live : last;
  const h = rows.find((r) => r.id === 'history');
  const items: { key: string; life: Life; name: string; say: string; at?: string }[] = [];
  if (j) { const [life, say] = lifeOf(j); items.push({ key: 'job', life, name: jobLabel(j.name), say }); }
  if (h && (h.state === 'warn' || h.state === 'ok') && h.at) {
    const say = String(h.detail ?? '').replace('{ago}', daysAgo(h.at));
    items.push({ key: 'history', life: h.state === 'warn' ? 'delayed' : 'done', name: h.label, say, at: h.at });
  }
  return (
    <Panel title={t('Imports, clips and chats')} id="work" note={items.length ? String(items.length) : undefined}>
      {items.length === 0 && (
        <Empty kind="first" action={<Button onClick={() => show('browse', true)}>{t('Open Browsing')}</Button>}>
          {t('Nothing has come in yet. Import browsing history under Browsing, or chat and note exports under Setup, and each import shows here from queued to done.')}
        </Empty>
      )}
      {items.map((x) => (
        <SettingsRow key={x.key} id={`work-${x.key}`} state={<LifeChip k={x.life} />} label={x.name} detail={x.say} value={x.at ? <DateLabel ts={x.at} /> : undefined} />
      ))}
    </Panel>
  );
}

const bizWord = (c: string) => ({ solo: t('Just you for now'), server: t('The team server was set up on this computer'), joined: t('You joined a team') } as Record<string, string>)[c];
function Edition() {
  const ed = useStore(app).edition;
  const choice = useStore(biz).choice;
  const e = EDITIONS.find((x) => x[0] === ed);
  if (!e) return null;
  const sub = e[2] + (ed !== 'student' ? ` ${t('Study and placement screens are off; your notes are unchanged.')}` : '') + (ed === 'business' && choice && bizWord(choice) ? ` ${bizWord(choice)}.` : '');
  return (
    <Panel title={t('Edition')} id="edition">
      <SettingsRow label={e[1]} detail={sub}
        actions={<><PageLink to="about" variant="quiet">{t('Change in About you')}</PageLink>{ed === 'business' && <Button onClick={() => show('business', true)}>{t('Open Keepfold Teams')}</Button>}</>} />
    </Panel>
  );
}

function ChatImport({ on }: { on: boolean }) {
  return (
    <Panel title={t('Past AI chats')} id="chat-import-board">
      <SettingsRow id="chat-import" label={t('Save new AI chats to your notes automatically')}
        detail={t('Turns your Claude Code, Codex, Gemini CLI and Copilot CLI sessions into chat pages every 5 minutes.')}
        check={{ switch: true, checked: on, onChange: async (v) => (await post('/api/app/chat-import', { enabled: v })) !== null }} />
      <Details id="chat-import-more" label={t('Details')}>
        <p>{t("A chat page holds your own messages and, after a question you asked, up to two sentences of the AI's answer (a coding session as a short summary of files and commits, never code or AI text), with keys and passwords removed. The chats you imported become pages too. No AI model is used. Chats in a category you set to skip are never saved.")}</p>
      </Details>
    </Panel>
  );
}

/* Something not working?: the details come from the server (no paths or notes); nothing is sent from
   here. The text is fetched with the board, so the click only writes the clipboard; a blocked copy shows
   the text selected for Ctrl+C. */
function Report({ url }: { url: string }) {
  const text = useRef<string | null>(null);
  const [shown, setShown] = useState<string | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const asking = useRef<Promise<string> | null>(null);
  const got = () => api<{ text: string }>('/api/status/report').then((r) => (text.current = r.text));
  // the report costs the server a second or more, so it is not asked for when the page opens: a pointer or the keyboard reaching Copy details starts it, and the click asks if that has not
  const warm = () => {
    if (text.current != null || asking.current) return;
    asking.current = got().finally(() => { asking.current = null; });
    asking.current.catch(() => {});
  };
  useEffect(() => { if (shown != null) { area.current?.focus(); area.current?.select(); } }, [shown]);
  const fail = () => {
    if (text.current == null) toast.error(t('Copy failed: the details did not load. Try again.'));
    else setShown(text.current);
  };
  return (
    <Panel title={t('Something not working?')} id="report">
      <SettingsRow label={t('Report a problem')} detail={t('Copy details, then paste them into the form. Nothing is sent until you submit it on GitHub.')}
        actions={<><span className="st-warm" onPointerEnter={warm} onFocus={warm}><CopyButton label={t('Copy details')} text={() => text.current ?? asking.current ?? got()} fail={fail} /></span><Button onClick={() => post('/api/open', { what: 'logs' })}>{t('Open logs folder')}</Button><ExtLink href={url}>{t('Report on GitHub')}</ExtLink></>} />
      {shown != null && (
        <div className="pad">
          <p className="soft">{t('Select the text and press {keys}.', { keys: COPY_KEY })}</p>
          <textarea ref={area} className="st-well" readOnly rows={8} aria-label={t('Problem report details')} value={shown} onFocus={(e) => e.currentTarget.select()} />
        </div>
      )}
    </Panel>
  );
}

function Connects({ lines }: { lines: string[] }) {
  return (
    <Collapsible.Root className="k-tile st-panel st-foldpanel" data-tone="card" id="connects">
      <Collapsible.Trigger className="st-foldtrigger">
        <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
        {t('Where Keepfold connects')}
      </Collapsible.Trigger>
      <Collapsible.Panel>
        <ul className="pad">{lines.map((t, i) => <li key={i}>{t}</li>)}</ul>
      </Collapsible.Panel>
    </Collapsible.Root>
  );
}

// the screen's one problem line: how many rows need you, and that the rest is working
function Problem({ rows }: { rows: Row[] }) {
  const n = rows.filter((r) => r.state === 'warn' || r.state === 'bad').length;
  if (!rows.length) return null;
  return (
    <p className="st-problem" id="problem">
      {n === 0 ? t('Everything on this computer is working.') : <><b>{tn(n, 'One thing needs you.', '{n} things need you.')}</b>{' '}{n === rows.length ? t('Fix it below.') : t('Everything else on this computer is working.')}</>}
    </p>
  );
}

function Status({ d }: { d: Data }) {
  const wn = d.whats_new ?? {};
  const [hidden, setHidden] = useState(false); // Got it or Close folded the card away
  const [manual, setManual] = useState(false); // Updates' What's new opened this version's card
  const [h, at] = useMemo(() => { const t = new Date(); return [`${pad2(t.getHours())}:${pad2(t.getMinutes())}`, t.toISOString()]; }, [d]);
  const pending = !!wn.show?.length && !hidden;
  const entries = pending ? wn.show! : manual && wn.current ? [wn.current] : null;
  const toH1 = () => { setHidden(true); setManual(false); (document.querySelector('main h1') as HTMLElement | null)?.focus(); };
  return (
    <>
      {entries && (
        <WhatsNew entries={entries} pending={pending} gone={toH1}
          onGotIt={async () => {
            if (!(await post('/api/whats_new/seen', {}))) return false;
            toast.ok(t('Read it again any time: Updates, What’s new.'));
            return true;
          }} />
      )}
      <Problem rows={d.rows ?? []} />
      <Computer rows={d.rows ?? []} hm={h} at={at} />
      <Pages pages={d.pages ?? {}} />
      <Work rows={d.rows ?? []} />
      <Edition />
      {!d.first_run && <ChatImport on={d.chat_import !== false} />}
      {d.update && <Updates u={d.update} current={wn.current ?? null} onNews={() => setManual(true)} />}
      {d.connects && d.connects.length > 0 && <Connects lines={d.connects} />}
      {d.issue_url && <Report url={d.issue_url} />}
      <LastAction section="status" />
    </>
  );
}

export const statusScreen = (d: Data) => <Status d={d} />;
