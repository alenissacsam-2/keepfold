import type { KeyboardEvent } from 'react';
import { post, egress } from '../actions';
import { noEgress } from './honest';
import { api, gone, reopen, T } from '../api';
import { setRecall } from '../eyes';
import { confirmDialog, toast } from '../feedback';
import { onJobEnd, type Job } from '../job';
import { t, tn } from '../i18n';
import { loadSection } from '../lifecycle';
import { createStore } from '../store';
import { canMove } from '../motion';

/* Chat's state and logic (INVENTORY R3), ported from app.js's chatS, send(), openChat() and the "#"
   picker. It lives above the screen, as app.js's chatS did: an answer keeps streaming while the
   person looks at another section, and the draft, the open chat and the picked pages survive a
   redraw. The screen (screens/chat.tsx) only draws it. */

export type Src = { n?: number; path: string; title?: string; kind: string; at?: number; len?: number; day?: string };
export type Conflict = { old: { path: string; title?: string; day?: string }; new: { path: string; title?: string; day?: string } };
/** What a //pref, //fact or //forget line of this chat saved: the words, and the event ids its Undo reverses (none: nothing was written). */
export type Saved = { say: string; events: string[] };
export type Off = { say: string; act?: string; model?: string };
export type Msg = {
  role: 'user' | 'assistant'; text: string; sources?: Src[]; searched?: Src[]; model?: string; t0?: number; step?: string;
  thinking?: boolean; seconds?: number; done?: boolean; stopped?: boolean; facts?: Facts; coverage?: Coverage; unquoted?: string[];
  quiet?: boolean; saved?: Saved[]; certainty?: string; horizon?: { first?: string; last?: string }; conflicts?: Conflict[]; off?: Off | null;
};
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Facts = any;
type Coverage = { read: number; matched: number; more?: boolean; also?: string[] };
export type Fail = { code: string; message: string };
export type FileLine = { id: string; name: string; unit: string; count: number; cut?: number; scan?: boolean; saved?: { title: string; path: string } | null };
export type ChatItem = { id: string; title: string; updated: string; count?: number };
export type Page = { id: string; title: string; kind?: string };
export type Settings = { length: string; temperature: number; passages: number; sources: Record<string, boolean>; history: boolean };
export type ChatData = {
  vault?: boolean; missing?: string[]; llm_error?: string | null; loads?: string | null; model?: string | null;
  settings?: Settings; chats?: ChatItem[]; files?: FileLine[];
};
type Tail = { m: Msg; fail?: Fail };

const PAGES_MAX = 3;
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

// the window-level drop guard: a file dropped beside a drop zone must never open in this tab
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => e.preventDefault());

// the Chat test's result, kept for the settings panel (app.js's outputs.chat)
onJobEnd.push((j) => {
  if (j.section === 'chat') cs.set({ test: j });
});

/* ---- scrolling: a sent message goes to the top of the view and the page stays there; it never chases the answer ----
   The reader came to read, so the page does not follow the streaming text past where the answer starts. While the answer is short it
   fits under the message; once its end is below the view, "Jump to latest" offers the way down. Room under the thread (its bottom padding)
   lets a short thread scroll far enough to put the message at the top, and shrinks as the answer fills it. */
/** px between the view's top and the sent message: 72 under the sticky chat bar (56 px and 16 px; it sticks from 1000 px up), else 24 */
const topPx = () => (window.matchMedia('(min-width: 1000px)').matches ? 72 : 24);
let anchorY: number | null = null, pad = 0;
const toEnd = () => window.scrollTo(0, document.documentElement.scrollHeight);
const atEnd = () => window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 48;
const log = () => document.getElementById('chat-log');
function room() {
  const el = log();
  if (!el || anchorY == null) return;
  // the page is never shorter than the window, so its scrollHeight cannot say how much is missing: measure the thread itself
  const end = el.getBoundingClientRect().bottom + window.scrollY - pad;
  pad = Math.max(0, anchorY + window.innerHeight - end);
  el.style.paddingBottom = pad ? `${pad + 4}px` : '';
}
function clearRoom() {
  anchorY = null;
  pad = 0;
  log()?.style.removeProperty('padding-bottom');
}
export function onScroll() {
  if (atEnd() && st().pill) cs.set({ pill: false });
}
/** Right after a message is sent: scroll it to the top of the view (instant under reduced motion). */
export function anchorSent() {
  const me = log()?.querySelectorAll('.msg.you');
  if (!me?.length) return;
  anchorY = Math.max(0, me[me.length - 1].getBoundingClientRect().top + window.scrollY - topPx());
  room();
  window.scrollTo({ top: anchorY, behavior: canMove() ? 'smooth' : 'instant' });
}
/** After a draw that added text: keep the room right, and offer the jump once the answer runs below the view. */
export function followEnd() {
  const el = log();
  if (!el) return; // Chat is not on screen
  room();
  if (!st().busy) anchorY = null;
  const below = el.getBoundingClientRect().bottom - pad > window.innerHeight; // the answer itself, not the room under it
  if (below !== st().pill) cs.set({ pill: below });
}
export function jumpToEnd() {
  cs.set({ pill: false });
  toEnd();
}

/* ---- opening, deleting ---- */
const input = () => document.getElementById('chat-input') as HTMLTextAreaElement | null;

function dropFiles() { // the chat is cleared: its files leave the app's memory too
  if (!st().files.length) return;
  cs.set({ files: [] });
  void post('/api/chat/file/remove', { all: true });
}
export async function openChat(id: string | null) {
  if (st().busy) return;
  clearRoom();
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
/* Deleting is irreversible, so its buttons are a HoldBtn: held, it runs removeChat or removeAll. A bare activation (a screen reader)
   opens the confirm dialog instead (deleteChat, deleteAll), which runs the same thing. */
export async function removeChat(c: ChatItem) {
  if (!(await post('/api/chat/delete', { id: c.id }))) return;
  if (st().id === c.id) {
    dropFiles();
    clearRoom();
    cs.set({ id: null, msgs: [], remembers: 0, tail: null });
  }
  void loadSection('chat');
}
export async function removeAll() {
  const r = await post<{ deleted: number }>('/api/chat/delete', { all: true });
  if (!r) return;
  clearRoom();
  toast.ok(tn(r.deleted, 'Deleted {n} chat.', 'Deleted {n} chats.', { n: String(r.deleted) }));
  cs.set({ id: null, msgs: [], remembers: 0, tail: null });
  void loadSection('chat');
}
export const deleteChat = (c: ChatItem) => confirmDialog({
  title: t('Delete this chat?'), ok: t('Delete'), cancelFirst: true,
  body: <p>{t('“{title}” is deleted from this computer. This cannot be undone.', { title: c.title })}</p>,
  run: () => removeChat(c),
});
export const deleteAll = () => confirmDialog({
  title: t('Delete all chats?'), ok: t('Delete'), cancelFirst: true,
  body: <p>{t('Every saved chat is deleted from this computer. This cannot be undone.')}</p>,
  run: removeAll,
});

/* ---- settings and the Chat test ---- */
export async function saveSetting(body: object): Promise<boolean> {
  const s = await post<Settings>('/api/chat/settings', body);
  if (!s) return false;
  cs.set({ settings: s });
  return true;
}
/* ---- files ---- */
export async function attachFile(f?: File | null) {
  if (!f || st().reading) return;
  const ext = (/\.[^.]+$/.exec(f.name) || [''])[0].toLowerCase();
  const err = !(ext in FILE_MAX) ? t('Attach a .pdf, .docx, .txt or .md file.')
    : f.size > FILE_MAX[ext] * 2 ** 20 ? t('This file is over {max} MB, the most Keepfold reads from one {ext} file.', { max: String(FILE_MAX[ext]), ext }) : null;
  cs.set({ fileErr: err, reading: err ? null : f.name });
  if (err) return;
  try {
    let x: Response; // the upload route Setup uses, with its checks (a fetch: Chat shows no upload progress)
    try {
      x = await fetch('/api/import/upload', {
        method: 'POST',
        headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/octet-stream', 'X-Keepfold-Name': encodeURIComponent(f.name) },
        body: f,
      });
    } catch {
      throw new Error(t('The app is not answering.'));
    }
    let data: { upload?: string; error?: string } = {};
    try {
      data = await x.json();
    } catch {
      /* no body */
    }
    if (!x.ok) throw new Error(data.error || t('The app answered {status}.', { status: String(x.status) }));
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
/** The composer's "#" button: put a "#" at the caret (after a space) and list pages, as typing it does. */
export function pkStart(ta: HTMLTextAreaElement) {
  const at = ta.selectionStart ?? ta.value.length, pre = ta.value.slice(0, at);
  const ins = (pre && !/\s$/.test(pre) ? ' ' : '') + '#';
  ta.value = pre + ins + ta.value.slice(at);
  cs.set({ draft: ta.value });
  ta.focus();
  ta.setSelectionRange(at + ins.length, at + ins.length);
  pk.set({ shut: -1 });
  pkInput(ta);
}
export function pkPick(ta: HTMLTextAreaElement, i: number) {
  const r = pk.get().rows[i], at = hashAt(ta);
  pkClose();
  pk.set({ shut: -1 });
  if (!r) return;
  if (!st().pages.some((p) => p.id === r.id)) {
    if (st().pages.length >= PAGES_MAX) return void toast(t('Up to 3 pages'));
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

/** Asks first when the reply would call Windows Hello (private notes on, the switch locked, something private in the vault): unlock, or answer without them. Cancel and Esc send nothing and keep the draft. */
export async function send() {
  if (st().busy || !st().draft.trim()) return sendNow();
  const r = await api<{ ask?: boolean }>('/api/chat/private', undefined, false, true).catch(() => null);
  if (!r?.ask) return sendNow();
  confirmDialog({
    title: t('Use your private notes for this answer?'), ok: t('Unlock private notes'),
    body: <p>{t('Your computer asks for your PIN, face or fingerprint once; your private notes then stay open while you use them.')}</p>,
    alt: { label: t('Answer without them'), run: () => sendNow('skip') },
    run: () => sendNow('unlock'),
  });
}

/** A non-2xx answer from the app: throw its message (a 401 also says the page lost its key). */
async function refuse(r: Response): Promise<never> {
  let data: { error?: string } = {};
  try {
    data = await r.json();
  } catch {
    /* no body */
  }
  if (r.status === 401) gone(t('This page lost its key.') + ' ' + reopen());
  throw new Error(data.error || t('The app answered {status}.', { status: String(r.status) }));
}

type Sent = { failed: Fail | null; remembers?: number };

/** One line of the answer stream: draw what it carries; an error or the remembered count go to `out`. */
function applyEvent(ev: any, draw: (p: Partial<Msg>) => void, text: string, out: Sent) {
  if (ev.id) cs.set({ id: ev.id });
  if (ev.t === 'start') draw({ model: ev.model });
  else if (ev.t === 'step') draw({ step: ev.s });
  else if (ev.t === 'done') {
    draw({ seconds: ev.seconds, done: true });
    if (ev.remembers != null) out.remembers = ev.remembers;
  } else if (ev.t === 'think') draw({ thinking: true });
  else if (ev.t === 'saved') draw({ saved: ev.saved });
  else if (ev.t === 'tok') draw({ text: text + ev.s });
  else if (ev.t === 'text') draw({ text: ev.s });
  else if (ev.t === 'facts') draw({ facts: ev.facts });
  else if (ev.t === 'src') {
    draw({ sources: ev.sources, searched: ev.searched || [], coverage: ev.coverage, unquoted: ev.unquoted || [], certainty: ev.certainty,
      horizon: ev.horizon, conflicts: ev.conflicts || [], off: ev.model_off });
  } else if (ev.t === 'err') out.failed = ev;
}

async function sendNow(choice?: 'unlock' | 'skip') {
  const s0 = st();
  if (s0.busy) return;
  const text = s0.draft.trim();
  if (!text) return void toast(t('Type a message first.'));
  const ctrl = new AbortController(), t0 = Date.now();
  const prior = s0.msgs, pages = s0.pages, files = s0.files;
  let m: Msg = { role: 'assistant', text: '', sources: [], model: s0.d?.model ?? undefined, t0 };
  const draw = (p: Partial<Msg>) => {
    m = { ...m, ...p };
    cs.set({ tail: { m } });
  };
  cs.set({ busy: { ctrl, t0 }, msgs: [...prior, { role: 'user', text }], tail: { m }, draft: '', pages: [], pill: false, fileErr: null });
  setRecall(true); // the rail eyes scan until the first text arrives
  input()?.focus();
  pkClose();
  pk.set({ shut: -1 });
  const out: Sent = { failed: null };
  let scanning = true;
  try {
    const r = await fetch('/api/chat', {
      method: 'POST', headers: { 'X-Keepfold-Token': T, 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: s0.id, text, ...(choice ? { private: choice } : {}), ...(files.length ? { files: files.map((f) => f.id) } : {}), ...(pages.length ? { pages: pages.map((p) => p.id) } : {}) }),
      signal: ctrl.signal,
    });
    if (!r.ok) await refuse(r);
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
        applyEvent(ev, draw, m.text, out);
        if (m.text && scanning) {
          scanning = false;
          setRecall(false); // the first text ends the recall
        }
      }
    }
  } catch (e) {
    if ((e as Error).name === 'AbortError') m = { ...m, stopped: true };
    else out.failed = { code: 'app', message: (e as Error).name === 'TypeError' ? t('The app is not answering.') : (e as Error).message };
  }
  setRecall(false);
  const { failed, remembers } = out;
  if (failed) {
    // these three: the question was not kept; it goes back in the box with its pages, to send again
    const back = ['app', 'not_set_up', 'no_local_model'].includes(failed.code);
    cs.set({ busy: null, tail: { m, fail: failed }, ...(back ? { msgs: prior, draft: text, pages } : {}) });
  } else {
    const keep = m.text || m.stopped;
    cs.set({ busy: null, tail: null, msgs: keep ? [...st().msgs, m] : st().msgs, ...(remembers != null ? { remembers } : {}) });
    // "Nothing left this computer" is judged from the egress record after the answer, never assumed
    if (keep) void egress().then((e) => cs.set({ msgs: st().msgs.map((x) => (x === m ? { ...m, quiet: noEgress(e, t0) } : x)) }));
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
