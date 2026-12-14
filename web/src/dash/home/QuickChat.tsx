import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Board } from '../../Board';
import Button from '../../Button';
import { t, tr } from '../../i18n';
import { dapi, dstream } from '../api';
import { md } from '../md';
import { readerBus } from '../reader/bus';
import { useCtx } from './ctx';

/* eslint-disable @typescript-eslint/no-explicit-any */
type Src = { n: number; title?: string; path: string };
type Out = { k: 'none' } | { k: 'thinking' } | { k: 'answer'; text: string; src: Src[] } | { k: 'fail'; code?: string; message: string };

/** Read a body of NDJSON: one event per line, whatever the chunk boundaries (a line may arrive in pieces). */
export async function readEvents(body: ReadableStream<Uint8Array>, on: (ev: any) => void) {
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

function Need({ what, why }: { what: 'llm' | 'setup'; why: string }) {
  return (
    <p className="qc-need">
      {why + ' '}
      <a href={what === 'llm' ? '/manage#llm' : '/manage#setup'}>{what === 'llm' ? t('Set up a local model') : t('Finish setup')}</a>
    </p>
  );
}


/* Quick chat: one question to the app's chat, the answer and its numbered sources. Built once and never
   remounted by a live update (its place in Home never changes), so it keeps its text and focus. */
export default function QuickChat() {
  const c = useCtx();
  const [q, setQ] = useState('');
  const [need, setNeed] = useState<ReactNode>(null);
  const [out, setOut] = useState<Out>({ k: 'none' });
  const chatId = useRef<string | null>(null), busy = useRef(false);
  const pages = useRef(c.home.pages);
  pages.current = c.home.pages;

  useEffect(() => {
    dapi('/api/chat').then((s) => {
      if ((s.missing || []).includes('llm')) {
        setNeed(<Need what="llm" why={c.personal ? t('No local model is set up yet, so this chat can only count and list what Keepfold keeps: your notes, saved chats, browsing.') : t('No local model is set up yet, so this chat can only count and list what Keepfold keeps: your notes, saved chats, browsing and study.')} />);
      } else if (s.loads) { // set up, not loaded: LM Studio loads it on the first question
        setNeed(<p className="qc-need">{tr('{model} is set up; LM Studio loads it into memory when you ask. To turn it off: {link}.', { model: s.loads, link: <a href="/manage#llm">{t('Local model')}</a> })}</p>);
      }
    }, () => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // the Brain's inspector (Ask about it) fills the box and focuses it, and sends nothing
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const on = (e: Event) => { setQ(String((e as CustomEvent).detail ?? '')); input.current?.focus(); };
    document.addEventListener('kf:quick-chat-fill', on);
    return () => document.removeEventListener('kf:quick-chat-fill', on);
  }, []);

  async function ask() {
    const text = q.trim();
    if (!text || busy.current) return;
    busy.current = true;
    setOut({ k: 'thinking' });
    let answer = '', src: Src[] = [], failed: { code?: string; message?: string } | null = null;
    try {
      const r = await dstream('/api/chat', { id: chatId.current, text });
      await readEvents(r.body!, (ev) => {
        if (ev.id) chatId.current = ev.id;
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
    if (failed) setOut({ k: 'fail', code: failed.code, message: failed.message || t('No answer.') });
    else {
      setQ('');
      setOut({ k: 'answer', text: answer || t('No answer.'), src });
    }
  }

  const byId = new Map(c.home.pages.map((p) => [p.id, p]));
  const resolve = (id: string) => byId.get(id) ?? null;
  const body = (() => {
    if (out.k === 'thinking') return <p className="muted">{t('Thinking…')}</p>;
    if (out.k === 'fail') {
      const what = out.code === 'no_local_model' ? 'llm' : out.code === 'not_set_up' ? 'setup' : null;
      return what ? <Need what={what} why={out.message} /> : <p className="qc-need">{out.message}</p>;
    }
    if (out.k === 'answer') {
      return (
        <>
          <div className="md">{md(out.text, { resolve, onOpen: (id: string) => readerBus.open(id) })}</div>
          {out.src.length > 0 && (
            <>
              <h3 className="qc-src">{t('Sources')}</h3>
              <div className="chip-list">
                {out.src.map((s) => {
                  const p = pages.current.find((x) => x.path === s.path), label = `${s.n} ${s.title || s.path}`;
                  return p
                    ? <button key={s.n} type="button" className="chip chip-btn" aria-label={t('Open source {n}: {title}', { n: String(s.n), title: p.title })} onClick={(e) => readerBus.open(p.id, e.currentTarget)}>{label}</button>
                    : <span key={s.n} className="chip">{label}</span>;
                })}
              </div>
            </>
          )}
        </>
      );
    }
    return null;
  })();
  return (
    <Board id="b-chat" title={t('Quick chat')} action={<a className="btn btn-secondary" href="/manage#chat">{t('Open full chat')}</a>}>
      <div className="qc">
        <label className="qc-label" htmlFor="qc-q">{t('Ask your notes')}</label>
        <div className="qc-row">
          <input id="qc-q" ref={input} type="text" autoComplete="off" value={q} onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); void ask(); } }} />
          <Button variant="primary" onClick={ask}>{t('Ask')}</Button>
        </div>
        <div>{need}</div>
        <div className="qc-out" aria-live="polite" aria-busy={out.k === 'thinking'}>{body}</div>
      </div>
    </Board>
  );
}
