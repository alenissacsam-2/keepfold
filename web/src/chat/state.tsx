import type { KeyboardEvent } from 'react';
import { post } from '../actions';
import { api, gone, reopen, T } from '../api';
import { setRecall } from '../eyes';
import { confirmDialog, toast } from '../feedback';
import { onJobEnd, poll, type Job } from '../job';
import { loadSection } from '../lifecycle';
import { show } from '../route';
import { createStore } from '../store';

/* Chat's state and logic (INVENTORY R3), ported from app.js's chatS, send(), openChat() and the "#"
   picker. It lives above the screen, as app.js's chatS did: an answer keeps streaming while the
   person looks at another section, and the draft, the open chat and the picked pages survive a
   redraw. The screen (screens/chat.tsx) only draws it. */

export type Src = { n?: number; path: string; title?: string; kind: string; at?: number; len?: number; day?: string };
export type Conflict = { old: { path: string; title?: string; day?: string }; new: { path: string; title?: string; day?: string } };
export type Off = { say: string; act?: string; model?: string };
export type Msg = {
  role: 'user' | 'assistant'; text: string; sources?: Src[]; searched?: Src[]; model?: string; t0?: number; step?: string;
  thinking?: boolean; seconds?: number; done?: boolean; stopped?: boolean; facts?: Facts; coverage?: Coverage; unquoted?: string[];
  certainty?: string; horizon?: { first?: string; last?: string }; conflicts?: Conflict[]; off?: Off | null;
};
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Facts = any;
export type Coverage = { read: number; matched: number; more?: boolean; also?: string[] };
export type Fail = { code: string; message: string };
export type FileLine = { id: string; name: string; unit: string; count: number; cut?: number; scan?: boolean; saved?: { title: string; path: string } | null };
export type ChatItem = { id: string; title: string; updated: string; count?: number };
export type Page = { id: string; title: string; kind?: string };
export type Settings = { length: string; temperature: number; passages: number; sources: Record<string, boolean>; history: boolean };
export type ChatData = {
  vault?: boolean; missing?: string[]; llm_error?: string | null; loads?: string | null; model?: string | null;
  settings?: Settings; chats?: ChatItem[]; files?: FileLine[];
};
export type Tail = { m: Msg; fail?: Fail };

export const PAGES_MAX = 3;
const FILE_MAX: Record<string, number> = { '.pdf': 200, '.docx': 200, '.txt': 5, '.md': 5 }; // MB, as askfile.LIMIT

export const cs = createStore({
  d: null as ChatData | null,
  chats: [] as ChatItem[],
  files: [] as FileLine[],
  settings: null as Settings | null,
  id: null as string | null,
  msgs: [] as Msg[],
  remembers: 0,
  draft: '',
  busy: null as { ctrl: AbortController; t0: number } | null,
  tail: null as Tail | null, // the answer being written, or the board of one that failed
  pages: [] as Page[],
  reading: null as string | null,
  fileErr: null as string | null,
  pill: false, // "New text": shown while an answer streams and the reader has scrolled up
  setOpen: false, // Chat settings: open state, remembered
  focus: false, // put the cursor in the message box after the next draw
  ask: '', // the welcome guide's question: sent once, as Enter sends it
  test: null as Job | null, // the last Chat test
});
const st = () => cs.get();

/** A new answer of GET /api/chat: the lists are replaced, unless an answer streams (never rebuild under it). */
export function syncData(d: ChatData) {
  if (st().busy) return cs.set({ d });
  cs.set({ d, chats: d.chats || [], files: d.files || [], settings: d.settings ?? st().settings });
}

/** The welcome guide's question: Chat opens and sends it once (no caller until the guide is ported). */
export const askChat = (q: string) => {
  cs.set({ ask: q });
  show('chat', true);
};

// the window-level drop guard: a file dropped beside a drop zone must never open in this tab
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => e.preventDefault());

// the Chat test's result, kept for the settings panel (app.js's outputs.chat)
onJobEnd.push((j) => {
  if (j.section === 'chat') cs.set({ test: j });
});

/* ---- days, in words ---- */
// hours: under a day in hours, then "n days ago" at any age
export function daysAgo(ts: string, hours = false): string {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return '';
  const hr = Math.floor((Date.now() - d.getTime()) / 36e5);
  if (hours && hr < 24) return hr < 1 ? 'less than an hour ago' : `${hr} hour${hr === 1 ? '' : 's'} ago`;
  const n = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  const day = new Date(d.getTime() - d.getTimezoneOffset() * 6e4).toISOString().slice(0, 10);
  return n <= 0 ? 'today' : n === 1 ? 'yesterday' : n < 7 || hours ? `${n} days ago` : day;
}

/* ---- scrolling: the page follows a streaming answer only while the reader is at the bottom ---- */
let follow = true;
const toEnd = () => window.scrollTo(0, document.documentElement.scrollHeight);
const atEnd = () => window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 48;
export function onScroll() {
  const end = atEnd();
  if (st().busy) follow = end;
  if (end && st().pill) cs.set({ pill: false });
}
/** After a draw that added text: follow it, or offer the jump. */
export function followEnd() {
  if (!document.getElementById('chat-log')) return; // Chat is not on screen
  if (follow) toEnd();
  else if (!st().pill) cs.set({ pill: true });
}
export function jumpToEnd() {
  follow = true;
  cs.set({ pill: false });
  toEnd();
}

/* ---- opening, deleting ---- */
const input = () => document.getElementById('chat-input') as HTMLTextAreaElement | null;

export function dropFiles() { // the chat is cleared: its files leave the app's memory too
  if (!st().files.length) return;
  cs.set({ files: [] });
  void post('/api/chat/file/remove', { all: true });
}
export async function openChat(id: string | null) {
  if (st().busy) return;
  if (!id) {
    dropFiles();
    cs.set({ id: null, msgs: [], remembers: 0, pages: [], tail: null, focus: true });
    return;
  }
  try {
    const r = await api<{ messages: Msg[]; remembers?: number }>('/api/chat/get?id=' + encodeURIComponent(id));
    cs.set({ id, msgs: r.messages, remembers: r.remembers || 0, tail: null, focus: true });
  } catch (e) {
    toast.error((e as Error).message);
  }
}
async function reloadChats() {
  try {
    cs.set({ chats: (await api<{ chats: ChatItem[] }>('/api/chat/list')).chats });
  } catch {
    /* the page says so */
  }
}
export function deleteChat(c: ChatItem) {
  confirmDialog({
    title: 'Delete this chat?', ok: 'Delete', hold: true,
    body: <p>{`“${c.title}” is deleted from this computer. This cannot be undone.`}</p>,
    run: async () => {
      if (!(await post('/api/chat/delete', { id: c.id }))) return;
      if (st().id === c.id) {
        dropFiles();
        cs.set({ id: null, msgs: [], remembers: 0, tail: null });
      }
      void loadSection('chat');
    },
  });
}
export function deleteAll() {
  confirmDialog({
    title: 'Delete all chats?', ok: 'Delete', hold: true,
    body: <p>Every saved chat is deleted from this computer. This cannot be undone.</p>,
    run: async () => {
      const r = await post<{ deleted: number }>('/api/chat/delete', { all: true });
      if (!r) return;
      toast.ok(`Deleted ${r.deleted} chat${r.deleted === 1 ? '' : 's'}.`);
      cs.set({ id: null, msgs: [], remembers: 0, tail: null });
      void loadSection('chat');
    },
  });
}

/* ---- settings and the Chat test ---- */
export async function saveSetting(body: object): Promise<boolean> {
  const s = await post<Settings>('/api/chat/settings', body);
  if (!s) return false;
  cs.set({ settings: s });
  return true;
}
/** A job: POST, then follow it on the job line. Too little disk space asks first (app.js job()). */
export async function runJob(path: string, body: object): Promise<unknown> {
  const r = await post<{ disk?: string }>(path, body);
  if (r?.disk) {
    confirmDialog({ title: 'Not enough free space', ok: 'Continue anyway', body: <p>{r.disk}</p>, run: () => runJob(path, { ...body, override: true }) });
    return null;
  }
  if (r) void poll();
  return r;
}

/* ---- files ---- */
export async function attachFile(f?: File | null) {
  if (!f || st().reading) return;
  const ext = (/\.[^.]+$/.exec(f.name) || [''])[0].toLowerCase();
  const err = !(ext in FILE_MAX) ? 'Attach a .pdf, .docx, .txt or .md file.'
    : f.size > FILE_MAX[ext] * 2 ** 20 ? `This file is over ${FILE_MAX[ext]} MB, the most Keepfold reads from one ${ext} file.` : null;
  cs.set({ fileErr: err, reading: err ? null : f.name });
  if (err) return;
  try {
    const x = await new Promise<XMLHttpRequest>((resolve, reject) => { // the upload route Setup uses, with its checks
      const r = new XMLHttpRequest();
      r.open('POST', '/api/import/upload');
      r.setRequestHeader('X-Keepfold-Token', T);
      r.setRequestHeader('Content-Type', 'application/octet-stream');
      r.setRequestHeader('X-Keepfold-Name', encodeURIComponent(f.name));
      r.onload = () => resolve(r);
      r.onerror = () => reject(new Error('The app is not answering.'));
      r.send(f);
    });
    let data: { upload?: string; error?: string } = {};
    try {
      data = JSON.parse(x.responseText);
    } catch {
      /* no body */
    }
    if (x.status < 200 || x.status > 299) throw new Error(data.error || `The app answered ${x.status}.`);
    const got = await api<FileLine>('/api/chat/attach', { upload: data.upload, name: f.name });
    cs.set({ files: [...st().files, got].slice(-3) }); // the server keeps 3: the oldest drops
  } catch (e) {
    cs.set({ fileErr: (e as Error).message });
  }
  cs.set({ reading: null });
}
export async function fileAction(path: '/api/chat/file/save' | '/api/chat/file/remove', id: string) {
  const r = await post<{ files: FileLine[] }>(path, { id });
  if (r) cs.set({ files: r.files });
}

/* ---- "#": pages to hand Chat (the server's chat.pick_list); a picked page is a line beside the
   files' and goes with the next message as `pages` ---- */
export const pk = createStore({ rows: [] as Page[], at: 0, start: -1, shut: -1 });
let pkTimer = 0, pkSeq = 0;
/** The "#words" just before the caret: at the start or after a space. */
function hashAt(ta: HTMLTextAreaElement) {
  const end = ta.selectionStart == null ? ta.value.length : ta.selectionStart;
  const m = /(^|\s)#([^#\n]{0,60})$/.exec(ta.value.slice(0, end));
  return m ? { start: m.index + m[1].length, end, q: m[2] } : null;
}
export function pkClose() {
  pkSeq += 1; // a search still on its way is dropped
  clearTimeout(pkTimer);
  pk.set({ rows: [] });
}
export function pkInput(ta: HTMLTextAreaElement) {
  const at = hashAt(ta);
  if (!at) pk.set({ shut: -1 });
  if (!at || at.start === pk.get().shut) return pkClose(); // Esc closed this "#" for good
  clearTimeout(pkTimer);
  const seq = ++pkSeq;
  pkTimer = window.setTimeout(async () => {
    let rows: Page[] = [];
    try {
      rows = (await api<{ pages?: Page[] }>('/api/chat/pages?q=' + encodeURIComponent(at.q))).pages || [];
    } catch {
      /* no list */
    }
    if (seq !== pkSeq) return; // typed on, or closed, meanwhile
    pk.set({ rows: rows.slice(0, 8), at: 0, start: at.start });
  }, 120);
}
export function pkPick(ta: HTMLTextAreaElement, i: number) {
  const r = pk.get().rows[i], at = hashAt(ta);
  pkClose();
  pk.set({ shut: -1 });
  if (!r) return;
  if (!st().pages.some((p) => p.id === r.id)) {
    if (st().pages.length >= PAGES_MAX) return void toast('Up to 3 pages');
    cs.set({ pages: [...st().pages, { id: r.id, title: r.title }] });
  }
  if (at) { // the "#words" go; the page is a line above the box instead
    ta.value = ta.value.slice(0, at.start) + ta.value.slice(at.end);
    cs.set({ draft: ta.value });
    ta.setSelectionRange(at.start, at.start);
  }
  ta.focus();
}
/** true: the open list took the key (Enter never sends then). */
export function pkKey(e: KeyboardEvent<HTMLTextAreaElement>, ta: HTMLTextAreaElement): boolean {
  const p = pk.get();
  if (!p.rows.length || e.nativeEvent.isComposing) return false;
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') pk.set({ at: (p.at + (e.key === 'ArrowDown' ? 1 : -1) + p.rows.length) % p.rows.length });
  else if (e.key === 'Enter' || e.key === 'Tab') pkPick(ta, p.at);
  else if (e.key === 'Escape') { // the text stays as typed; an answer streaming goes on
    pk.set({ shut: p.start });
    pkClose();
    e.stopPropagation();
  } else return false;
  e.preventDefault();
  return true;
}

/* ---- sending: POST /api/chat answers as NDJSON, one event per line ---- */
export const stop = () => st().busy?.ctrl.abort();

export async function send() {
  const s0 = st();
  if (s0.busy) return;
  const text = s0.draft.trim();
  if (!text) return void toast('Type a message first.');
  const ctrl = new AbortController(), t0 = Date.now();
  const prior = s0.msgs, pages = s0.pages, files = s0.files;
  let m: Msg = { role: 'assistant', text: '', sources: [], model: s0.d?.model ?? undefined, t0 };
  const draw = (p: Partial<Msg>) => {
    m = { ...m, ...p };
    cs.set({ tail: { m } });
  };
  follow = true;
  cs.set({ busy: { ctrl, t0 }, msgs: [...prior, { role: 'user', text }], tail: { m }, draft: '', pages: [], pill: false, fileErr: null });
  setRecall(true); // the rail eyes scan until the first text arrives
  window.scrollTo(0, document.documentElement.scrollHeight);
  input()?.focus();
  pkClose();
  pk.set({ shut: -1 });
  let failed: Fail | null = null, remembers: number | undefined, scanning = true;
  try {
    const r = await fetch('/api/chat', {
      method: 'POST', headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: s0.id, text, ...(files.length ? { files: files.map((f) => f.id) } : {}), ...(pages.length ? { pages: pages.map((p) => p.id) } : {}) }),
      signal: ctrl.signal,
    });
    if (!r.ok) {
      let data: { error?: string } = {};
      try {
        data = await r.json();
      } catch {
        /* no body */
      }
      if (r.status === 401) gone('This page lost its key. ' + reopen());
      throw new Error(data.error || `The app answered ${r.status}.`);
    }
    const reader = r.body!.getReader(), dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i: number;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line) continue;
        const ev = JSON.parse(line);
        if (ev.t === 'wait') continue; // the server's keepalive while the model is quiet
        if (ev.id) cs.set({ id: ev.id });
        if (ev.t === 'start') draw({ model: ev.model });
        else if (ev.t === 'step') draw({ step: ev.s });
        else if (ev.t === 'done') {
          draw({ seconds: ev.seconds, done: true });
          if (ev.remembers != null) remembers = ev.remembers;
        } else if (ev.t === 'think') draw({ thinking: true });
        else if (ev.t === 'tok') draw({ text: m.text + ev.s });
        else if (ev.t === 'text') draw({ text: ev.s });
        else if (ev.t === 'facts') draw({ facts: ev.facts });
        else if (ev.t === 'src') {
          draw({ sources: ev.sources, searched: ev.searched || [], coverage: ev.coverage, unquoted: ev.unquoted || [], certainty: ev.certainty,
            horizon: ev.horizon, conflicts: ev.conflicts || [], off: ev.model_off });
        } else if (ev.t === 'err') failed = ev;
        if (m.text && scanning) {
          scanning = false;
          setRecall(false); // the first text ends the recall
        }
      }
    }
  } catch (e) {
    if ((e as Error).name === 'AbortError') m = { ...m, stopped: true };
    else failed = { code: 'app', message: (e as Error).name === 'TypeError' ? 'The app is not answering.' : (e as Error).message };
  }
  setRecall(false);
  if (failed) {
    // these three: the question was not kept; it goes back in the box with its pages, to send again
    const back = ['app', 'not_set_up', 'no_local_model'].includes(failed.code);
    cs.set({ busy: null, tail: { m, fail: failed }, ...(back ? { msgs: prior, draft: text, pages } : {}) });
  } else {
    const keep = m.text || m.stopped;
    cs.set({ busy: null, tail: null, msgs: keep ? [...st().msgs, m] : st().msgs, ...(remembers != null ? { remembers } : {}) });
  }
  input()?.focus({ preventScroll: true });
  if (!failed) await reloadChats();
}

/** The Stop button doubles as Send; a click within 400 ms of sending is a double click on Send. */
export function sendOrStop() {
  const b = st().busy;
  if (!b) return void send();
  if (Date.now() - b.t0 > 400) b.ctrl.abort();
}
