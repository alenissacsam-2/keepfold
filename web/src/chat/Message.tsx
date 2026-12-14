import { Check, Copy } from 'lucide-react';
import { useEffect, useReducer, useRef, useState } from 'react';
import { job, post } from '../actions';
import { Row } from '../Board';
import Button from '../Button';
import IndexCard from '../IndexCard';
import Torn from '../Torn';
import { api } from '../api';
import { announce, toast } from '../feedback';
import { show } from '../route';
import { Md } from './Md';
import { type Conflict, type Facts, type Fail, type Msg, type Off, type Src } from './state';

/* One message of the log: the user's slip, the answer with its citations, sources, passage and
   evidence, the facts Keepfold computed, and the boards of an answer that did not come. Every server
   string is a text node. */
const KIND: Record<string, string> = { note: 'note', chat: 'chat', browse: 'browsing', file: 'file' };
const MISSING: Record<string, [string, string, string, string]> = {
  embed: ['Search model', 'not downloaded', 'Finds the notes and pages that answer your question. A one-time download.', 'Set up the search model'],
  llm: ['Local model', 'not running', 'Writes the answer on this computer, never in the cloud. Start Ollama or LM Studio, or set one up (a download of a few GB).', 'Set up a local model'],
};
const noop = () => {};
const skey = (s: Src) => `${s.path}|${s.at || 0}|${s.len || 0}`;

/** What is still missing, and the button that sets each up (the missing board over the log, and a failed answer's). */
export function Missing({ keys, why }: { keys: string[]; why?: string | null }) {
  return (
    <IndexCard className="board chat-missing">
      <p className="pad soft">{why || 'Chat needs two things on this computer. Still missing:'}</p>
      {keys.map((k) => {
        const [title, value, help, label] = MISSING[k];
        return <Row key={k} title={title} value={value} sub={help} actions={<Button onClick={() => show('setup', true)}>{label}</Button>} />;
      })}
    </IndexCard>
  );
}

export function User({ m }: { m: Msg }) {
  return (
    <div className="msg you">
      <div className="who">You</div>
      <Md text={m.text} cite={noop} />
    </div>
  );
}

// each stage with a live count, so a slow one never looks frozen
function Thinking({ m }: { m: Msg }) {
  const [, tick] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    const t = setInterval(tick, 1000);
    return () => clearInterval(t);
  }, []);
  const secs = Math.floor((Date.now() - (m.t0 ?? Date.now())) / 1000);
  return <p className="thinking">{`${m.thinking ? 'Thinking' : m.step || 'Sending your question'}… ${secs} s`}</p>;
}

function CopyButton({ text }: { text: () => string }) {
  const [done, setDone] = useState(false);
  const t = useRef(0);
  useEffect(() => () => clearTimeout(t.current), []);
  const copy = () => Promise.resolve().then(() => navigator.clipboard.writeText(text())).then(
    () => {
      announce('Copied');
      setDone(true);
      clearTimeout(t.current);
      t.current = window.setTimeout(() => setDone(false), 1500);
    },
    () => toast.error('Copy failed; select the answer and copy it.'),
  );
  return (
    <Button variant="quiet" onClick={copy}>
      <span className="cp" data-done={done} aria-hidden="true">
        <Copy className="cp-copy" size={16} strokeWidth={1.75} />
        <Check className="cp-done" size={16} strokeWidth={1.75} />
      </span>
      {done ? 'Copied' : 'Copy'}
    </Button>
  );
}

const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const monthYear = (ym: string) => { const [y, mo] = String(ym).split('-'); return MON[Number(mo) - 1] ? `${MON[Number(mo) - 1]} ${y}` : String(ym); };
const dayText = (d?: string) => { const [y, mo, da] = String(d || '').split('-'); return MON[Number(mo) - 1] && da ? `${Number(da)} ${MON[Number(mo) - 1]} ${y}` : ''; };
const withDay = (d?: string) => (dayText(d) ? ` (${dayText(d)})` : '');

// the server's chat.model_off: no local model wrote this answer, why, and the one way to fix it
function OffLine({ o }: { o: Off }) {
  return (
    <p className="soft small off">
      <span>{o.say}</span>{' '}
      {o.act === 'on' && <Button variant="quiet" onClick={() => show('llm', true)}>Turn on</Button>}
      {o.act === 'lms' && <Button variant="quiet" onClick={() => job('/api/llm/load', { model: o.model })}>Start LM Studio</Button>}
    </p>
  );
}

// the facts Keepfold computed (chat_facts), above the model's words: exactly as counted
const FACT_NOUN: Record<string, string> = { notes: 'notes', chats: 'saved AI chats', journal: 'journal lines', browsing: 'visits', study: 'study events' };
const FACT_SRC: Record<string, string> = { notes: 'notes', chats: 'chats', journal: 'journal', browsing: 'browsing', study: 'study' };
const PAGE_KIND: Record<string, string> = { inventory: 'pages', schedule: 'coming up', decisions: 'decisions' };
function FactsBox({ f }: { f: Facts }) {
  const n = (x: number) => Number(x).toLocaleString();
  const period = f.period ? (f.period[0] === f.period[1] ? f.period[0] : `${f.period[0]} to ${f.period[1]}`) : 'all time';
  let head: [string | number, string];
  if (f.kind === 'count') head = [n(f.total), f.unit === 'days' ? 'days' : f.focus ? FACT_NOUN[f.focus] : 'mentions'];
  else if (f.kind === 'timeline') head = [n(f.total), `items across ${n(f.rows.length + (f.more || 0))} ${f.unit}s`];
  else if (f.kind === 'about' || f.kind === 'compare') head = [n(f.total), 'mentions'];
  else if (f.kind === 'gaps') head = [n(f.total), f.page ? `pages under ${f.page.title}` : 'topic pages found'];
  else if (PAGE_KIND[f.kind]) head = [n(f.total), f.kind === 'inventory' ? f.query : PAGE_KIND[f.kind]];
  else head = f.item ? [f.item.day, `${f.kind} time: ${f.item.title} (${FACT_SRC[f.item.source] || f.item.source})`] : ['0', 'matches'];
  let lines: string[] = [];
  if (f.kind === 'about' && f.first) lines = [`First ${f.first.day}, last ${f.last.day}` + (f.page ? `, page: ${f.page.title}` : '')];
  if (f.kind === 'compare') lines = (f.rows || []).map((r: Facts) => `${r.term}: ${n(r.total)}` + (r.page ? `, most in ${r.page.title} (written ${r.page.day})` : ''));
  if (f.kind === 'gaps') {
    lines = (f.rows || []).slice(0, 10).map((r: Facts) => `${r.title}, last changed ${r.day}`);
    if (f.unopened?.length) lines.push(`Searched, opened nothing: ${f.unopened.join('; ')}`);
  }
  if (PAGE_KIND[f.kind]) { // chat_pages: rows {title, day} and, for a decision, what replaced it
    lines = (f.rows || []).slice(0, 10).map((r: Facts) => `${r.day || 'undated'}, ${r.title}`
      + (r.replaced_by ? `, replaced by ${r.replaced_by}` : r.replaced ? `, ${r.status}` : ''));
    if (f.total > lines.length) lines.push(`and ${n(f.total - lines.length)} more`);
  }
  const cov = f.coverage || {};
  return (
    <div className="facts" role="group" aria-label="Facts computed by Keepfold">
      <div className="fx-top">
        <span className="fx-ttl">Computed from your data</span>
        <span className="soft">{period}</span>
        {f.query && <span className="soft">{`“${f.query}”`}</span>}
      </div>
      <div className="fx-head"><span className="fx-n">{head[0]}</span><span>{head[1]}</span></div>
      {lines.map((l, i) => <div key={i} className="fx-line">{l}</div>)}
      {Object.keys(f.sources || {}).length > 0 && (
        <div className="fx-src">
          {Object.entries(f.sources as Record<string, number>).map(([s, c]) => (
            <span key={s} className="fx-chip"><span className="tag">{FACT_SRC[s] || s}</span><span>{n(c)}</span></span>
          ))}
        </div>
      )}
      {cov.read != null && (
        <div className="fx-cov">
          {`Counted all ${n(cov.matched)} matches in ${n(cov.read)} items read`}
          {cov.off?.length ? `. Switched off: ${cov.off.join(', ')}` : ''}
        </div>
      )}
    </div>
  );
}

// the exact passage a source stands for (GET /api/chat/passage, under the switches of now)
type Pv = { data?: { kind: string; title?: string; heading?: string; text?: string; locked?: boolean }; error?: string };
function Passage({ s, p, close, unlock }: { s: Src; p: Pv; close: () => void; unlock: () => void }) {
  return (
    <div className="passage" role="region" aria-label={`Passage ${s.n || ''}`.trim()}>
      {p.error ? <p className="soft small">{p.error}</p> : !p.data ? <p className="thinking">Opening the passage…</p> : (
        <>
          <div className="pv-where">
            <span className="tag">{KIND[p.data.kind] || p.data.kind}</span>
            <strong>{p.data.title || s.path}</strong>
            {p.data.heading && <span className="soft">{`› ${p.data.heading}`}</span>}
          </div>
          <div className="pv-text">{p.data.text || '(this part of the page is empty now)'}</div>
        </>
      )}
      <div className="msg-acts">
        {p.data?.locked
          ? <Button variant="quiet" onClick={unlock}>Unlock Private</Button>
          : <Button variant="quiet" onClick={() => post('/api/open', { what: 'page', path: s.path })}>Open the page in Obsidian</Button>}
        <Button variant="quiet" onClick={close}>Close</Button>
      </div>
    </div>
  );
}

/** An answer: `live` while it streams (a caret, no Copy, no evidence yet). */
export function Bot({ m, live }: { m: Msg; live: boolean }) {
  const [shown, setShown] = useState<Src | null>(null);
  const [p, setP] = useState<Pv | null>(null);
  const req = useRef<object | null>(null);
  const extra = useRef<Record<string, Src>>({}); // a conflict's page that is not one of the sources, by path
  const open = async (s: Src) => {
    if (s.kind === 'file') return; // its text is not kept: the pill names the page
    if (shown && skey(shown) === skey(s)) {
      req.current = null;
      setShown(null);
      setP(null);
      return;
    }
    const mine = {};
    req.current = mine;
    setShown(s);
    setP({});
    let r: Pv;
    try {
      r = { data: await api(`/api/chat/passage?path=${encodeURIComponent(s.path)}&at=${s.at || 0}&len=${s.len || 0}`) };
    } catch (e) {
      r = { error: (e as Error).message };
    }
    if (req.current === mine) setP(r);
  };
  const cite = (n: string) => {
    const s = (m.sources || []).find((x) => String(x.n) === String(n));
    if (s) void open(s);
  };
  const isOpen = (s: Src) => !!shown && skey(shown) === skey(s);
  const srcs = m.sources || [], searched = m.searched || [];
  const pill = (s: Src, label: string, i: number) => (
    s.kind === 'file'
      ? <span key={i} className="src-pill" data-n={s.n}><span className="ct">{label}</span><span className="tag">{KIND.file}</span></span>
      : (
        <button key={i} type="button" className="src-pill" data-n={s.n} aria-pressed={isOpen(s)} title="Show the passage" onClick={() => open(s)}>
          <span className="ct">{label}</span><span className="tag">{KIND[s.kind] || s.kind}</span>
        </button>
      )
  );
  const pageLink = (x: Conflict['new']) => {
    const s = [...srcs, ...searched].find((y) => y.path === x.path) || (extra.current[x.path] ??= { path: x.path, kind: 'note', at: 0, len: 0 });
    return <button type="button" className="linkbtn" aria-pressed={isOpen(s)} onClick={() => open(s)}>{x.title || x.path}</button>;
  };
  const cov = m.coverage;
  const c = m.certainty, hz = m.horizon;
  const evidence = !live && !m.stopped && c;
  return (
    <div className="msg bot">
      <div className="who">
        <span>Keepfold</span>
        {m.model === 'Keepfold' ? <span>from your data</span> : m.model ? <span>{m.model}</span> : null}
        {!live && m.seconds ? <span>{`${Math.round(m.seconds)} s`}</span> : null}
      </div>
      {m.off && !live && <OffLine o={m.off} />}
      {m.facts && <FactsBox f={m.facts} />}
      {live && !m.text ? <Thinking m={m} />
        : m.thinking && !m.text ? <p className="thinking">thinking…</p>
          : <Md text={m.text} cite={cite} open={shown ? String(shown.n) : null} caret={live} />}
      {shown && p && <Passage s={shown} p={p} close={() => void open(shown)}
        unlock={async () => {
          const u = await post<{ unlocked?: boolean; message?: string }>('/api/home/unlock', {});
          if (!u) return;
          if (u.unlocked) { const s = shown; setShown(null); setP(null); void open(s); } else toast(u.message || 'Private items stay hidden.', { long: true });
        }} />}
      {!live && m.text && (
        <div className="msg-acts">
          <CopyButton text={() => m.text.replace(/\s*\[\d+(?:\s*,\s*\d+)*\]/g, '')} />
        </div>
      )}
      {!srcs.length && searched.length > 0 && (
        <div className="chat-src"><span className="soft small">Searched, not cited</span>{searched.map((s, i) => pill(s, s.title || s.path, i))}</div>
      )}
      {srcs.length > 0 && (
        <div className="chat-src"><span className="soft small">Sources</span>{srcs.map((s, i) => pill(s, `${s.n}. ${s.title || s.path}`, i))}</div>
      )}
      {evidence && (
        <p className="chat-evidence">
          <span>
            {c === 'exact' ? 'Exact: counted or quoted from your pages'
              : c === 'grounded' ? `From ${srcs.length} of your pages`
                : c === 'thin' ? <><strong>Thin</strong>: check the sources</> : 'Nothing on record'}
          </span>
          {(c === 'thin' || c === 'none') && hz?.first && hz.last && <>{' '}<span className="hz">{`Your data covers ${monthYear(hz.first)} to ${monthYear(hz.last)}`}</span></>}
        </p>
      )}
      {evidence && (m.conflicts || []).map((x, i) => (
        <p key={i} className="chat-evidence chat-conflict">
          Changed: {pageLink(x.new)}{`${withDay(x.new.day)} replaces `}{pageLink(x.old)}{withDay(x.old.day)}
        </p>
      ))}
      {cov && !live && (
        <p className="soft small cov">
          {`Read ${cov.read} of ${cov.matched}${cov.more ? '+' : ''} match${cov.matched === 1 && !cov.more ? '' : 'es'}`}
          {cov.also?.length ? `. Also searched: ${cov.also.join(', ')}` : ''}
        </p>
      )}
      {/* quotes no cited passage holds: the model may have made them up */}
      {m.unquoted && m.unquoted.length > 0 && !live && (
        <p className="soft small cov qflag">{`Quote not found in a cited passage: ${m.unquoted.map((q) => `“${q}”`).join(', ')}`}</p>
      )}
      {m.stopped && <p className="soft small stopped"><Torn size={12} /> Stopped before the end.</p>}
    </div>
  );
}

/** An answer that did not come: the board with its action (a missing piece sets up; the rest says why). */
export function Failed({ fail }: { fail: Fail }) {
  if (fail.code === 'not_set_up' || fail.code === 'no_local_model') return <Missing keys={[fail.code === 'not_set_up' ? 'embed' : 'llm']} why={fail.message} />;
  return (
    <IndexCard className="board chat-fail" role="group" aria-label="No answer">
      <Row title={<span className="fail-t"><Torn /> No answer</span>} sub={fail.message} />
    </IndexCard>
  );
}
