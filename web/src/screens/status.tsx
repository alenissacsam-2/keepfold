import { Collapsible } from '@base-ui/react/collapsible';
import { Select } from '@base-ui/react/select';
import { Check, ChevronDown, ChevronRight } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { State } from '../Board';
import { Card, Empty, LifeChip, type Life } from './card';
import Button from '../Button';
import CopyButton from '../CopyButton';
import ExtLink from '../ExtLink';
import SettingsRow from '../SettingsRow';
import Torn from '../Torn';
import { job, post } from '../actions';
import { api } from '../api';
import { SavedMark, toast, useSaved } from '../feedback';
import { LastAction } from '../lastaction';
import { loadSection } from '../lifecycle';
import DateLabel from '../DateLabel';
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
  install?: { label: string; license?: string }; page?: string; action?: { label: string; go: string };
};
type Data = {
  rows?: Row[]; first_run?: boolean; chat_import?: boolean; update?: U; issue_url?: string; connects?: string[];
  whats_new?: { show?: News[]; current?: News | null };
};

const LOGIN_HINT = t('New history comes in only while Keepfold runs. Start the receiver at login to keep it going in the background.');
const COPY_KEY = (navigator.platform || '').startsWith('Mac') ? 'Cmd+C' : 'Ctrl+C';
const pad2 = (n: number) => String(n).padStart(2, '0');

// Start at login's job name says it ended: the toast was app.js finish()'s
onJobEnd.push((j) => {
  if (j.name === 'Start at login' && !j.error) toast.ok(t('The receiver now starts at login.'));
});

function Computer({ rows, hm, at }: { rows: Row[]; hm: string; at: string }) {
  // at most one primary on the board: the first Check or Failed row's first fix
  const lead = rows.findIndex((r) => (r.state === 'warn' || r.state === 'bad') && (r.import?.length || r.login_hint || r.resume || r.fix || r.install));
  return (
    <Card title={t('This computer')} id="computer"
      note={tr('Checked {when}', { when: <DateLabel ts={at} words={hm} /> })}
      action={<Button variant="quiet" onClick={() => loadSection('status', true)}>{t('Check again')}</Button>}>
      {rows.length === 0 && <p className="pad soft">{t('Nothing to check yet. Check again in a moment.')}</p>}
      {rows.map((r, i) => {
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
              {r.action && <Button onClick={() => show(r.action!.go, true)}>{r.action.label}</Button>}
            </>} />
        );
      })}
    </Card>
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
  if (j.running) return ['forming', j.line ? firstLine(j.line) : t('{name} is under way.', { name: j.name })];
  const w = jobWord(j);
  if (w === 'done') return ['done', t('{name} finished.', { name: j.name })];
  if (w === 'failed') return ['failed', firstLine(j.error) || t('{name} did not finish. Check again, then copy the details under Something not working?', { name: j.name })];
  if (w === 'cancelled') return ['delayed', t('{name} was cancelled. Nothing was changed; run it again any time.', { name: j.name })];
  return ['delayed', `${j.name} ${jobWordText(w)}.`];
}
function Work({ rows }: { rows: Row[] }) {
  const live = useStore(jobs).view?.j;
  const last = useStore(lastWork).j;
  const j = live && WORK.test(live.name) ? live : last;
  const h = rows.find((r) => r.id === 'history');
  const items: { key: string; life: Life; name: string; say: string; at?: string }[] = [];
  if (j) { const [life, say] = lifeOf(j); items.push({ key: 'job', life, name: j.name, say }); }
  if (h && (h.state === 'warn' || h.state === 'ok') && h.at) {
    const say = String(h.detail ?? '').replace('{ago}', daysAgo(h.at));
    items.push({ key: 'history', life: h.state === 'warn' ? 'delayed' : 'done', name: h.label, say, at: h.at });
  }
  return (
    <Card title={t('Imports, clips and chats')} id="work" note={items.length ? String(items.length) : undefined}>
      {items.length === 0 && (
        <Empty kind="first" action={<Button onClick={() => show('browse', true)}>{t('Open Browsing')}</Button>}>
          {t('Nothing has come in yet. Import your past history under Browsing, and each import shows here from queued to done.')}
        </Empty>
      )}
      {items.map((x) => (
        <SettingsRow key={x.key} id={`work-${x.key}`} state={<LifeChip k={x.life} />} label={x.name} detail={x.say} value={x.at ? <DateLabel ts={x.at} /> : undefined} />
      ))}
    </Card>
  );
}

const bizWord = (c: string) => ({ solo: t('Just you for now'), server: t('The team server was set up on this computer'), joined: t('You joined a team') } as Record<string, string>)[c];
function Edition() {
  const ed = useStore(app).edition;
  const choice = useStore(biz).choice;
  const e = EDITIONS.find((x) => x[0] === ed);
  if (ed === 'student' || !e) return null; // Student is today's app and shows no card
  const sub = `${e[2]} ${t('Study and placement screens are off; your notes are unchanged.')}` + (ed === 'business' && choice && bizWord(choice) ? ` ${bizWord(choice)}.` : '');
  return (
    <Card title={t('Edition')} id="edition">
      <SettingsRow label={e[1]} value={ed === 'business' ? t('Business') : t('Personal')} detail={sub}
        actions={<><Button onClick={() => show('about', true)}>{t('Change')}</Button>{ed === 'business' && <Button onClick={() => show('business', true)}>{t('Business screen')}</Button>}</>} />
    </Card>
  );
}

function ChatImport({ on }: { on: boolean }) {
  return (
    <Card title={t('Past AI chats')} id="chat-import-board">
      <SettingsRow id="chat-import" label={t('Save new AI chats to your notes automatically')}
        detail={t("Every 5 minutes, your Claude Code, Codex, Gemini CLI and Copilot CLI sessions and the chats you imported become chat pages: your own messages and, after a question you asked, up to two sentences of the AI's answer (a coding session as a short summary of files and commits, never code or AI text), with keys and passwords removed. No AI model is used. Chats in a category you set to skip are never saved.")}
        check={{ checked: on, onChange: async (v) => (await post('/api/app/chat-import', { enabled: v })) !== null }} />
    </Card>
  );
}

/* The interface language (G19): "Same as this computer" clears the choice; a pick is stored and the page reloads in it.
   Each option is read in its own language (lang), so a screen reader says the name right. */
type Lang = { code: string; name: string; english: string; status?: string | null };
type Langs = { language: string; chosen: boolean; languages: Lang[] };
const AUTO = '';
function Language() {
  const [d, setD] = useState<Langs | null>(null);
  useEffect(() => {
    let live = true;
    api<Langs>('/api/app/language').then((x) => live && setD(x), () => {});
    return () => { live = false; };
  }, []);
  if (!d) return null;
  const auto = (navigator.platform || '').startsWith('Win') ? t('Same as Windows') : t('Same as this computer');
  const label = (l: Lang) => [l.name, l.english !== l.name ? l.english : '', l.status === 'machine draft' ? t('machine draft') : ''].filter(Boolean).join(', ');
  const opts = [{ value: AUTO, label: auto, code: undefined as string | undefined }, ...d.languages.map((l) => ({ value: l.code, label: label(l), code: l.code }))];
  return (
    <Card title={t('Language')} id="language-board">
      <SettingsRow id="language-field" label={t('Language')}
        detail={t('Hindi and Malayalam were translated by an AI model and have not been checked by a native speaker yet. To send a better word, use Report a problem.')}
        actions={
          <Select.Root value={d.chosen ? d.language : AUTO} items={opts.map(({ value, label }) => ({ value, label }))} onValueChange={async (v) => {
            if (await post('/api/app/language', { language: v === AUTO ? null : v })) location.reload();
          }}>
            <Select.Trigger id="language" className="select" aria-label={t('Language')}>
              <Select.Value />
              <Select.Icon><ChevronDown size={16} strokeWidth={1.75} aria-hidden="true" /></Select.Icon>
            </Select.Trigger>
            <Select.Portal>
              <Select.Positioner className="select-pos" sideOffset={4} alignItemWithTrigger={false}>
                <Select.Popup className="select-popup">
                  <Select.List>
                    {opts.map((o) => (
                      <Select.Item key={o.value} value={o.value} className="select-item" lang={o.code}>
                        <Select.ItemIndicator className="select-check"><Check size={14} strokeWidth={2} aria-hidden="true" /></Select.ItemIndicator>
                        <Select.ItemText lang={o.code}>{o.label}</Select.ItemText>
                      </Select.Item>
                    ))}
                  </Select.List>
                </Select.Popup>
              </Select.Positioner>
            </Select.Portal>
          </Select.Root>
        } />
    </Card>
  );
}

/* app.hotkey: quick capture's key, desktop app only; `taken`: another app holds it */
type Hotkey = { desktop: boolean; key: string; choices: { key: string; label: string }[]; taken?: boolean; note?: string | null };
function QuickCapture() {
  const [hk, setHk] = useState<Hotkey | null>(null);
  const [saved, save] = useSaved();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    api<Hotkey>('/api/app/hotkey').then((d) => live && setHk(d), () => {}); // api() said why
    return () => { live = false; };
  }, []);
  const taken = (s: Hotkey) => {
    const c = s.choices.find((x) => x.key === s.key);
    return s.taken && c ? t('{key} is taken by another app. Pick another.', { key: c.label }) : '';
  };
  let ctl: ReactNode = null;
  if (hk && !hk.desktop) ctl = <span className="soft">{hk.note || t('Only in the desktop app.')}</span>;
  else if (hk) {
    ctl = (
      <div className="hk" ref={box}>
        <Select.Root value={hk.key} items={hk.choices.map((c) => ({ value: c.key, label: c.label }))} onValueChange={async (k) => {
          const before = hk;
          setHk({ ...hk, key: k as string });
          const s = await post<Hotkey>('/api/app/hotkey', { hotkey: k });
          if (!s) return setHk(before); // the error toast said why
          setHk(s);
          save(box.current);
        }}>
          <Select.Trigger id="hotkey" className="select" aria-label={t('Quick capture key')}>
            <Select.Value />
            <Select.Icon><ChevronDown size={16} strokeWidth={1.75} aria-hidden="true" /></Select.Icon>
          </Select.Trigger>
          <Select.Portal>
            <Select.Positioner className="select-pos" sideOffset={4} alignItemWithTrigger={false}>
              <Select.Popup className="select-popup">
                <Select.List>
                  {hk.choices.map((c) => (
                    <Select.Item key={c.key} value={c.key} className="select-item">
                      <Select.ItemIndicator className="select-check"><Check size={14} strokeWidth={2} aria-hidden="true" /></Select.ItemIndicator>
                      <Select.ItemText>{c.label}</Select.ItemText>
                    </Select.Item>
                  ))}
                </Select.List>
              </Select.Popup>
            </Select.Positioner>
          </Select.Portal>
        </Select.Root>
        <SavedMark on={saved} />
      </div>
    );
  }
  const note = hk?.desktop ? taken(hk) : '';
  return (
    <Card title={t('Quick capture')} id="quick-capture">
      <SettingsRow id="hotkey-field" label={t('Quick capture key')} actions={ctl}
        detail={hk?.desktop ? <p id="hotkey-taken" className="taken" role="status">{note && <><Torn />{note}</>}</p> : undefined} />
    </Card>
  );
}

/* Something not working?: the details come from the server (no paths or notes); nothing is sent from
   here. The text is fetched with the board, so the click only writes the clipboard; a blocked copy shows
   the text selected for Ctrl+C. */
function Report({ url }: { url: string }) {
  const text = useRef<string | null>(null);
  const [shown, setShown] = useState<string | null>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const got = () => api<{ text: string }>('/api/status/report').then((r) => (text.current = r.text));
  useEffect(() => { got().catch(() => {}); }, []); // the click asks again
  useEffect(() => { if (shown != null) { area.current?.focus(); area.current?.select(); } }, [shown]);
  const fail = () => {
    if (text.current == null) toast.error(t('Copy failed: the details did not load. Try again.'));
    else setShown(text.current);
  };
  return (
    <Card title={t('Something not working?')} id="report">
      <SettingsRow label={t('Report a problem')} detail={t('Copy details, then paste them into the form. Nothing is sent until you submit it on GitHub.')}
        actions={<><CopyButton label={t('Copy details')} text={() => text.current ?? got()} fail={fail} /><ExtLink href={url}>{t('Report on GitHub')}</ExtLink></>} />
      {shown != null && (
        <div className="pad">
          <p className="soft">{t('Select the text and press {keys}.', { keys: COPY_KEY })}</p>
          <textarea ref={area} className="inset mono" readOnly rows={8} aria-label={t('Problem report details')} value={shown} onFocus={(e) => e.currentTarget.select()} />
        </div>
      )}
    </Card>
  );
}

function Connects({ lines }: { lines: string[] }) {
  return (
    <Collapsible.Root className="board foldlist r3-card icard icard-notch" id="connects">
      <Collapsible.Trigger className="foldlist-trigger">
        <ChevronRight className="foldlist-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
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
    <p className="r3-problem" id="problem">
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
  const toH1 = () => { setHidden(true); setManual(false); (document.querySelector('#s-status h1') as HTMLElement | null)?.focus(); };
  const openNews = () => { setManual(true); setTimeout(() => document.getElementById('whats-new-h')?.focus(), 0); };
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
      <Work rows={d.rows ?? []} />
      <Edition />
      {!d.first_run && <ChatImport on={d.chat_import !== false} />}
      {!d.first_run && <Language />}
      {!d.first_run && <QuickCapture />}
      {d.update && <Updates u={d.update} current={wn.current ?? null} onNews={() => { if (document.getElementById('whats-new-h')) document.getElementById('whats-new-h')!.focus(); else openNews(); }} />}
      {d.connects && d.connects.length > 0 && <Connects lines={d.connects} />}
      {d.issue_url && <Report url={d.issue_url} />}
      <LastAction section="status" />
    </>
  );
}

export const statusScreen = (d: Data) => <Status d={d} />;
