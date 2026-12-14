import { Check, Copy } from 'lucide-react';
import { useEffect, useReducer, useRef, useState } from 'react';
import { job, post } from '../actions';
import { Row } from '../Board';
import Button from '../Button';
import IndexCard from '../IndexCard';
import Torn from '../Torn';
import { api } from '../api';
import { announce, toast } from '../feedback';
import { t, tc, tn, tr } from '../i18n';
import { show } from '../route';
import { Md } from './Md';
import { type Conflict, type Facts, type Fail, type Msg, type Off, type Src } from './state';

/* One message of the log: the user's slip, the answer with its citations, sources, passage and
   evidence, the facts Keepfold computed, and the boards of an answer that did not come. Every server
   string is a text node. */
const KIND: Record<string, string> = { note: t('note'), chat: t('chat'), browse: t('browsing'), file: t('file') };
const MISSING: Record<string, [string, string, string, string]> = {
  embed: [t('Search model'), t('not downloaded'), t('Finds the notes and pages that answer your question. A one-time download.'), t('Set up the search model')],
  llm: [t('Local model'), t('not running'), t('Writes the answer on this computer, never in the cloud. Start Ollama or LM Studio, or set one up (a download of a few GB).'), t('Set up a local model')],
};
const noop = () => {};
const skey = (s: Src) => `${s.path}|${s.at || 0}|${s.len || 0}`;

/** What is still missing, and the button that sets each up (the missing board over the log, and a failed answer's). */
export function Missing({ keys, why }: { keys: string[]; why?: string | null }) {
  return (
    <IndexCard className="board chat-missing">
      <p className="pad soft">{why || t('Chat needs two things on this computer. Still missing:')}</p>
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
      <div className="who">{t('You')}</div>
      <Md text={m.text} cite={noop} />
    </div>
  );
}

// each stage with a live count, so a slow one never looks frozen
function Thinking({ m }: { m: Msg }) {
  const [, tick] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    const tm = setInterval(tick, 1000);
    return () => clearInterval(tm);
  }, []);
  const secs = Math.floor((Date.now() - (m.t0 ?? Date.now())) / 1000);
  return <p className="thinking">{t('{what}… {secs} s', { what: m.thinking ? t('Thinking') : m.step || t('Sending your question'), secs: String(secs) })}</p>;
}

function CopyButton({ text }: { text: () => string }) {
  const [done, setDone] = useState(false);
  const tm = useRef(0);
  useEffect(() => () => clearTimeout(tm.current), []);
  const copy = () => Promise.resolve().then(() => navigator.clipboard.writeText(text())).then(
    () => {
      announce(t('Copied'));
      setDone(true);
      clearTimeout(tm.current);
      tm.current = window.setTimeout(() => setDone(false), 1500);
    },
    () => toast.error(t('Copy failed; select the answer and copy it.')),
  );
  return (
    <Button variant="quiet" onClick={copy}>
      <span className="cp" data-done={done} aria-hidden="true">
        <Copy className="cp-copy" size={16} strokeWidth={1.75} />
        <Check className="cp-done" size={16} strokeWidth={1.75} />
      </span>
      {done ? t('Copied') : t('Copy')}
    </Button>
  );
}

const MON = [tc('month', 'Jan'), tc('month', 'Feb'), tc('month', 'Mar'), tc('month', 'Apr'), tc('month', 'May'), tc('month', 'Jun'), tc('month', 'Jul'), tc('month', 'Aug'), tc('month', 'Sep'), tc('month', 'Oct'), tc('month', 'Nov'), tc('month', 'Dec')];
const monthYear = (ym: string) => { const [y, mo] = String(ym).split('-'); return MON[Number(mo) - 1] ? `${MON[Number(mo) - 1]} ${y}` : String(ym); };
const dayText = (d?: string) => { const [y, mo, da] = String(d || '').split('-'); return MON[Number(mo) - 1] && da ? `${Number(da)} ${MON[Number(mo) - 1]} ${y}` : ''; };
// "N days" and the like, for the timeline's head: day, week, month, year are counted words
const span = (k: number, unit: string, n: (x: number) => string) => {
  const o = { n: n(k) };
  return unit === 'day' ? tn(k, '{n} day', '{n} days', o) : unit === 'week' ? tn(k, '{n} week', '{n} weeks', o)
    : unit === 'month' ? tn(k, '{n} month', '{n} months', o) : unit === 'year' ? tn(k, '{n} year', '{n} years', o) : `${n(k)} ${unit}s`;
};
const readLine = (cov: { read: number; matched: number; more?: boolean | number }) =>
  tn(cov.matched === 1 && !cov.more ? 1 : 2, 'Read {read} of {matched}{plus} match', 'Read {read} of {matched}{plus} matches',
    { read: String(cov.read), matched: String(cov.matched), plus: cov.more ? '+' : '' });
const withDay = (d?: string) => (dayText(d) ? ` (${dayText(d)})` : '');

// the server's chat.model_off: no local model wrote this answer, why, and the one way to fix it
function OffLine({ o }: { o: Off }) {
  return (
    <p className="soft small off">
      <span>{o.say}</span>{' '}
      {o.act === 'on' && <Button variant="quiet" onClick={() => show('llm', true)}>{t('Turn on')}</Button>}
      {o.act === 'lms' && <Button variant="quiet" onClick={() => job('/api/llm/load', { model: o.model })}>{t('Start LM Studio')}</Button>}
    </p>
  );
}

// the facts Keepfold computed (chat_facts), above the model's words: exactly as counted
const FACT_NOUN: Record<string, string> = { notes: t('notes'), chats: t('saved AI chats'), journal: t('journal lines'), browsing: t('visits'), study: t('study events') };
const FACT_SRC: Record<string, string> = { notes: t('notes'), chats: t('chats'), journal: t('journal'), browsing: t('browsing'), study: t('study') };
const PAGE_KIND: Record<string, string> = { inventory: t('pages'), schedule: t('coming up'), decisions: t('decisions') };
function FactsBox({ f }: { f: Facts }) {
  const n = (x: number) => Number(x).toLocaleString();
  const period = f.period ? (f.period[0] === f.period[1] ? f.period[0] : t('{from} to {to}', { from: f.period[0], to: f.period[1] })) : t('all time');
  const ti = f.item ? { title: f.item.title, src: FACT_SRC[f.item.source] || f.item.source } : { title: '', src: '' };
  let head: [string | number, string];
  if (f.kind === 'count') head = [n(f.total), f.unit === 'days' ? t('days') : f.focus ? FACT_NOUN[f.focus] : t('mentions')];
  else if (f.kind === 'timeline') head = [n(f.total), t('items across {span}', { span: span(f.rows.length + (f.more || 0), f.unit, n) })];
  else if (f.kind === 'about' || f.kind === 'compare') head = [n(f.total), t('mentions')];
  else if (f.kind === 'gaps') head = [n(f.total), f.page ? t('pages under {title}', { title: f.page.title }) : t('topic pages found')];
  else if (PAGE_KIND[f.kind]) head = [n(f.total), f.kind === 'inventory' ? f.query : PAGE_KIND[f.kind]];
  else head = f.item ? [f.item.day, (f.kind === 'first' ? t('first time: {title} ({src})', ti) : f.kind === 'last' ? t('last time: {title} ({src})', ti) : `${f.kind} time: ${ti.title} (${ti.src})`)] : ['0', t('matches')];
  let lines: string[] = [];
  if (f.kind === 'about' && f.first) lines = [f.page ? t('First {first}, last {last}, page: {title}', { first: f.first.day, last: f.last.day, title: f.page.title }) : t('First {first}, last {last}', { first: f.first.day, last: f.last.day })];
  if (f.kind === 'compare') lines = (f.rows || []).map((r: Facts) => (r.page ? t('{term}: {total}, most in {title} (written {day})', { term: r.term, total: n(r.total), title: r.page.title, day: r.page.day }) : t('{term}: {total}', { term: r.term, total: n(r.total) })));
  if (f.kind === 'gaps') {
    lines = (f.rows || []).slice(0, 10).map((r: Facts) => t('{title}, last changed {day}', { title: r.title, day: r.day }));
    if (f.unopened?.length) lines.push(t('Searched, opened nothing: {list}', { list: f.unopened.join('; ') }));
  }
  if (PAGE_KIND[f.kind]) { // chat_pages: rows {title, day} and, for a decision, what replaced it
    lines = (f.rows || []).slice(0, 10).map((r: Facts) => {
      const row = { day: r.day || t('undated'), title: r.title };
      return r.replaced_by ? t('{day}, {title}, replaced by {by}', { ...row, by: r.replaced_by }) : r.replaced ? t('{day}, {title}, {status}', { ...row, status: r.status }) : t('{day}, {title}', row);
    });
    if (f.total > lines.length) lines.push(t('and {n} more', { n: n(f.total - lines.length) }));
  }
  const cov = f.coverage || {};
  return (
    <div className="facts" role="group" aria-label={t('Facts computed by Keepfold')}>
      <div className="fx-top">
        <span className="fx-ttl">{t('Computed from your data')}</span>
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
          {cov.off?.length ? t('Counted all {matched} matches in {read} items read. Switched off: {list}', { matched: n(cov.matched), read: n(cov.read), list: cov.off.join(', ') })
            : t('Counted all {matched} matches in {read} items read', { matched: n(cov.matched), read: n(cov.read) })}
        </div>
      )}
    </div>
  );
}

// the exact passage a source stands for (GET /api/chat/passage, under the switches of now)
type Pv = { data?: { kind: string; title?: string; heading?: string; text?: string; locked?: boolean }; error?: string };
function Passage({ s, p, close, unlock }: { s: Src; p: Pv; close: () => void; unlock: () => void }) {
  return (
    <div className="passage" role="region" aria-label={s.n ? t('Passage {n}', { n: String(s.n) }) : t('Passage')}>
      {p.error ? <p className="soft small">{p.error}</p> : !p.data ? <p className="thinking">{t('Opening the passage…')}</p> : (
        <>
          <div className="pv-where">
            <span className="tag">{KIND[p.data.kind] || p.data.kind}</span>
            <strong>{p.data.title || s.path}</strong>
            {p.data.heading && <span className="soft">{`› ${p.data.heading}`}</span>}
          </div>
          <div className="pv-text">{p.data.text || t('(this part of the page is empty now)')}</div>
        </>
      )}
      <div className="msg-acts">
        {p.data?.locked
          ? <Button variant="quiet" onClick={unlock}>{t('Unlock Private')}</Button>
          : <Button variant="quiet" onClick={() => post('/api/open', { what: 'page', path: s.path })}>{t('Open the page in Obsidian')}</Button>}
        <Button variant="quiet" onClick={close}>{t('Close')}</Button>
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
        <button key={i} type="button" className="src-pill" data-n={s.n} aria-pressed={isOpen(s)} title={t('Show the passage')} onClick={() => open(s)}>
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
        {m.model === 'Keepfold' ? <span>{t('from your data')}</span> : m.model ? <span>{m.model}</span> : null}
        {!live && m.seconds ? <span>{t('{n} s', { n: String(Math.round(m.seconds)) })}</span> : null}
      </div>
      {m.off && !live && <OffLine o={m.off} />}
      {m.facts && <FactsBox f={m.facts} />}
      {live && !m.text ? <Thinking m={m} />
        : m.thinking && !m.text ? <p className="thinking">{t('thinking…')}</p>
          : <Md text={m.text} cite={cite} open={shown ? String(shown.n) : null} caret={live} />}
      {shown && p && <Passage s={shown} p={p} close={() => void open(shown)}
        unlock={async () => {
          const u = await post<{ unlocked?: boolean; message?: string }>('/api/home/unlock', {});
          if (!u) return;
          if (u.unlocked) { const s = shown; setShown(null); setP(null); void open(s); } else toast(u.message || t('Private items stay hidden.'), { long: true });
        }} />}
      {!live && m.text && (
        <div className="msg-acts">
          <CopyButton text={() => m.text.replace(/\s*\[\d+(?:\s*,\s*\d+)*\]/g, '')} />
        </div>
      )}
      {!srcs.length && searched.length > 0 && (
        <div className="chat-src"><span className="soft small">{t('Searched, not cited')}</span>{searched.map((s, i) => pill(s, s.title || s.path, i))}</div>
      )}
      {srcs.length > 0 && (
        <div className="chat-src"><span className="soft small">{t('Sources')}</span>{srcs.map((s, i) => pill(s, `${s.n}. ${s.title || s.path}`, i))}</div>
      )}
      {evidence && (
        <p className="chat-evidence">
          <span>
            {c === 'exact' ? t('Exact: counted or quoted from your pages')
              : c === 'grounded' ? t('From {n} of your pages', { n: String(srcs.length) })
                : c === 'thin' ? tr('{thin}: check the sources', { thin: <strong>{t('Thin')}</strong> }) : t('Nothing on record')}
          </span>
          {(c === 'thin' || c === 'none') && hz?.first && hz.last && <>{' '}<span className="hz">{t('Your data covers {from} to {to}', { from: monthYear(hz.first), to: monthYear(hz.last) })}</span></>}
        </p>
      )}
      {evidence && (m.conflicts || []).map((x, i) => (
        <p key={i} className="chat-evidence chat-conflict">
          {tr('Changed: {new}{newDay} replaces {old}{oldDay}', { new: pageLink(x.new), newDay: withDay(x.new.day), old: pageLink(x.old), oldDay: withDay(x.old.day) })}
        </p>
      ))}
      {cov && !live && (
        <p className="soft small cov">
          {cov.also?.length ? t('{matches}. Also searched: {list}', { matches: readLine(cov), list: cov.also.join(', ') }) : readLine(cov)}
        </p>
      )}
      {/* quotes no cited passage holds: the model may have made them up */}
      {m.unquoted && m.unquoted.length > 0 && !live && (
        <p className="soft small cov qflag">{t('Quote not found in a cited passage: {quotes}', { quotes: m.unquoted.map((q) => `“${q}”`).join(', ') })}</p>
      )}
      {m.stopped && <p className="soft small stopped"><Torn size={12} /> {t('Stopped before the end.')}</p>}
    </div>
  );
}

/** An answer that did not come: the board with its action (a missing piece sets up; the rest says why). */
export function Failed({ fail }: { fail: Fail }) {
  if (fail.code === 'not_set_up' || fail.code === 'no_local_model') return <Missing keys={[fail.code === 'not_set_up' ? 'embed' : 'llm']} why={fail.message} />;
  return (
    <IndexCard className="board chat-fail" role="group" aria-label={t('No answer')}>
      <Row title={<span className="fail-t"><Torn /> {t('No answer')}</span>} sub={fail.message} />
    </IndexCard>
  );
}
