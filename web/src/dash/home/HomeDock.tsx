import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { Btn, Tile } from '../../kit';
import { useHtmlFlag } from '../../hooks';
import { flash } from '../../eyes';
import { toast } from '../../feedback';
import { useStore } from '../../store';
import { t, tr } from '../../i18n';
import Dock from '../../shell/Dock';
import { dapi, dstream } from '../api';
import { md } from '../md';
import { readerBus, rd } from '../reader/bus';
import { useHome } from './ctx';
import { edition } from './model';

/* eslint-disable @typescript-eslint/no-explicit-any */
type Src = { n: number; title?: string; path: string };
type Out = { k: 'none' } | { k: 'thinking' } | { k: 'answer'; text: string; src: Src[] } | { k: 'fail'; code?: string; message: string };

/** Read a body of NDJSON: one event per line, whatever the chunk boundaries (a line may arrive in pieces). */
async function readEvents(body: ReadableStream<Uint8Array>, on: (ev: any) => void) {
  const rd = body.getReader(), dec = new TextDecoder();
  let buf = '';
  for (;;) {
    const { value, done } = await rd.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i: number;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i).trim();
      buf = buf.slice(i + 1);
      if (line) on(JSON.parse(line));
    }
  }
}

const FIX = { llm: '#llm', setup: '#setup' }; // the app pages that fix each need
const Need = ({ what, why }: { what: 'llm' | 'setup'; why: string }) => (
  <p className="hm-need-line">{why + ' '}<a href={FIX[what]}>{what === 'llm' ? t('Set up a local model') : t('Finish setup')}</a></p>
);

/** What the answer box shows for the current state: thinking, a failure with its fix, or the answer with its sources. */
function AnswerBody({ out, pages }: { out: Out; pages: NonNullable<ReturnType<typeof useHome>>['pages'] }) {
  const byId = new Map(pages.map((p) => [p.id, p]));
  if (out.k === 'thinking') return <p className="hm-soft">{t('Thinking…')}</p>;
  if (out.k === 'fail') {
    const what = out.code === 'no_local_model' ? 'llm' : out.code === 'not_set_up' ? 'setup' : null;
    return what ? <Need what={what} why={out.message} /> : <p className="hm-need-line">{out.message}</p>;
  }
  if (out.k !== 'answer') return null;
  return (
    <>
      <div className="md md-box">{md(out.text, { resolve: (id: string) => byId.get(id) ?? null, onOpen: (id: string) => readerBus.open(id) })}</div>
      {out.src.length > 0 && (
        <ul className="hm-chips" aria-label={t('Sources')}>
          {out.src.map((s) => {
            const p = pages.find((x) => x.path === s.path), label = `${s.n} ${s.title || s.path}`;
            return <li key={s.n}>{p
              ? <button type="button" data-user-content aria-label={t('Open source {n}: {title}', { n: String(s.n), title: p.title })} onClick={(e) => readerBus.open(p.id, e.currentTarget)}>{label}</button>
              : <span data-user-content>{label}</span>}</li>;
          })}
        </ul>
      )}
    </>
  );
}

// The ask bar of Home and the Brain: Enter asks the app's chat (the answer and its numbered sources open above the bar, on the page
// the person is on), Ctrl or Meta Enter keeps the line (the call the desktop's quick capture box makes), Escape closes the answer.
// `frame` words the question for the page (the Brain names the picked cluster). Live only: the snapshot has no dock (App.tsx).
export default function HomeDock({ placeholder, frame }: { placeholder?: string; frame?: (text: string) => string } = {}) {
  const home = useHome();
  const reading = useStore(rd).id != null; // the reader is up: the box says it is about that page
  const memory = !!home && !edition(home).studies;
  const [need, setNeed] = useState<ReactNode>(null);
  const [out, setOut] = useState<Out>({ k: 'none' });
  const [focused, setFocused] = useState(false); // the "no local model" note shows only while the box is in use
  const [hint, setHint] = useState<string | null>(null); // Start here's "Add a test" points the box at an example line, until the box loses focus
  const chat = useRef<string | null>(null), busy = useRef(false), input = useRef<HTMLInputElement>(null);
  const pages = home?.pages ?? [];

  useEffect(() => {
    dapi('/api/chat').then((s) => {
      if ((s.missing || []).includes('llm')) setNeed(<Need what="llm" why={memory ? t('No local model is set up yet, so this chat can only count and list what Keepfold keeps: your notes, saved chats, browsing.') : t('No local model is set up yet, so this chat can only count and list what Keepfold keeps: your notes, saved chats, browsing and study.')} />);
      else if (s.loads) setNeed(<p className="hm-need-line">{tr('{model} is set up; LM Studio loads it into memory when you ask. To turn it off: {link}.', { model: s.loads, link: <a href="#llm">{t('Local model')}</a> })}</p>);
    }, () => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // the Brain's inspector (Ask about it) fills the box and focuses it, and sends nothing
  useEffect(() => {
    const on = (e: Event) => { if (input.current) { input.current.value = String((e as CustomEvent).detail ?? ''); input.current.focus(); } };
    document.addEventListener('kf:quick-chat-fill', on);
    return () => document.removeEventListener('kf:quick-chat-fill', on);
  }, []);

  useEffect(() => {
    const on = (e: Event) => { setHint(String((e as CustomEvent).detail ?? '') || null); input.current?.focus(); };
    document.addEventListener('kf:dock-hint', on);
    return () => document.removeEventListener('kf:dock-hint', on);
  }, []);

  // A pasted web address is clipped as a page (the server's `keepfold clip` path, which fetches it); anything else is kept as a line.
  async function clip(url: string): Promise<boolean> {
    const p = toast.progress(t('Saving the page…'));
    try {
      p.done((await dapi('/api/study/clip', { url })).said);
      flash('saving', 1000);
      return true;
    } catch (e) {
      p.fail((e as Error).message);
      return false;
    }
  }

  async function keep(text: string): Promise<boolean> {
    if (/^https?:\/\/\S+$/i.test(text)) return clip(text);
    try {
      const r = await dapi('/api/capture', { text });
      toast.ok(r.said || t('Kept.'));
      flash('saving', 1000); // the mascot's happy eyes
      return true;
    } catch (e) {
      toast.error((e as Error).message);
      return false;
    }
  }

  async function ask(text: string): Promise<boolean> {
    if (busy.current) return false;
    busy.current = true;
    setOut({ k: 'thinking' });
    let answer = '', src: Src[] = [], failed: { code?: string; message?: string } | null = null;
    try {
      const r = await dstream('/api/chat', { id: chat.current, text: frame ? frame(text) : text });
      await readEvents(r.body!, (ev) => {
        if (ev.id) chat.current = ev.id;
        if (ev.t === 'tok') answer += ev.s;
        else if (ev.t === 'text') answer = ev.s;
        else if (ev.t === 'src') src = ev.sources || [];
        else if (ev.t === 'err') failed = ev;
        if ((ev.t === 'tok' || ev.t === 'text') && answer) setOut({ k: 'answer', text: answer, src: [] });
      });
    } catch (e) {
      failed = { code: 'app', message: (e as Error).name === 'TypeError' ? t('The app is not answering.') : (e as Error).message };
    }
    busy.current = false;
    if (failed) {
      setOut({ k: 'fail', code: failed.code, message: failed.message || t('No answer.') });
      return false;
    }
    setOut({ k: 'answer', text: answer || t('No answer.'), src });
    return true;
  }

  useHtmlFlag('docked'); // shell.css: the page leaves room for the dock
  const open = out.k !== 'none';
  const close = (e: KeyboardEvent) => { if (e.key === 'Escape' && open) { e.stopPropagation(); setOut({ k: 'none' }); input.current?.focus(); } };
  return (
    <div className="hm-dockbox" onKeyDown={close} onFocus={() => setFocused(true)} onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) { setFocused(false); setHint(null); } }}>
      {(open || (focused && need)) && (
        <Tile as="section" className="hm-answer" data-open={open || undefined} aria-label={t('Ask your notes')}>
          <div aria-live="polite" aria-busy={out.k === 'thinking'}>{open ? <AnswerBody out={out} pages={pages} /> : need}</div>
          {open && (
            <div className="hm-answer-foot">
              <a className="hm-open" href="#chat">{t('Open full chat')}</a>
              {out.k !== 'thinking' && <Btn variant="ghost" sm onClick={() => { setOut({ k: 'none' }); input.current?.focus(); }}>{t('Close')}</Btn>}
            </div>
          )}
        </Tile>
      )}
      <Dock inputRef={input} placeholder={reading ? t('Ask about this page…') : hint ?? placeholder ?? (memory ? t('Keep a thought, or ask about anything') : t('Ask or keep anything'))} hint urlHint onAsk={ask} onKeep={keep} />
    </div>
  );
}
