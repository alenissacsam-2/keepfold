import { Crosshair, Gem, X } from 'lucide-react';
import { isValidElement, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Btn, Chip, Pill, State } from '../../kit';
import { keyInput } from '../../motion';
import Tip from '../../Tip';
import { toast } from '../../feedback';
import { useStore } from '../../store';
import { langOf, t, tn } from '../../i18n';
import { dapi } from '../api';
import { setTag, showPage } from '../brain/store';
import { modelOf, stateWord, type Model } from '../brain/model';
import { fmtDay, regionColor, STATE_SHAPE, STATE_WORD } from '../home/model';
import { useLayer } from '../layers';
import { md, mdInline, type MdOptions } from '../md';
import { LIVE } from '../mode';
import { kindWord } from '../search';
import { dash, type Home, type Page } from '../store';
import { RemoveBtn } from '../remove';
import { readerBus, rd } from './bus';
import CopyBtn from './CopyBtn';
import { propRows, typeWord } from './props';
import { splitChatHead, type ChatHead } from '../../title';
import { shownTitle } from '../../titleText';
import { backlinks, blobInfo, filePrompt, groupCounts, nextText, obsidianUrl, promptFor, VERDICT } from './model';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The reader (S-9, X6): one `aside` for every tab. Note text is text: the body goes through md() (no images, no hrefs from
// the note), every other field is a text child. The only href is the Obsidian one, built from the vault's name and path.
const ico = { size: 16, strokeWidth: 1.75, 'aria-hidden': true } as const;
const open = (id: string) => readerBus.open(id);

// The one topic swatch: the data colour as a dot, a ring in ink-soft when the topic is unfiled.
const TopicDot = ({ color }: { color?: string | null }) => <span className={color ? 'rdot' : 'rdot rdot-none'} aria-hidden="true" style={color ? { background: color } : undefined} />;

// The sheet heading already says the title: drop the body's first block when it is an H1 (md() draws it as h4.md-h1) with the same text.
const textOf = (n: ReactNode): string => (Array.isArray(n) ? n.map(textOf).join('') : isValidElement<{ children?: ReactNode }>(n) ? textOf(n.props.children) : typeof n === 'string' || typeof n === 'number' ? String(n) : '');
// "How does BFS work? token [redacted]" heads the body, "How does BFS work?" the sheet: the heading's words match when they open the body's.
const words = (s: string) => shownTitle(s.trim()).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
function dropTitleH1(nodes: ReactNode[], title: string): ReactNode[] {
  const h = nodes[0];
  return isValidElement<{ className?: string }>(h) && h.props.className === 'md-h1' && words(textOf(h)).startsWith(words(title)) ? nodes.slice(1) : nodes;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return <><h3>{title}</h3>{children}</>;
}
const titleOf = (m: Model, id: string) => (m.pages.get(id) ?? m.gn.get(id) ?? { title: id }).title as string;
function PageChip({ m, id }: { m: Model; id: string }) {
  return m.pages.has(id) || m.gn.has(id)
    ? <Chip onClick={() => open(id)}>{titleOf(m, id)}</Chip>
    : <Pill className="wl-missing">{id}</Pill>;
}

function Concept({ home, m, n }: { home: Home; m: Model; n: any }) {
  const d = home.details?.[n.id] ?? {};
  if (n.kind !== 'concept') {
    const dom = m.gn.get(n.domain), c = groupCounts(home, n), total = Object.values(c).reduce((a, b) => a + b, 0);
    return (
      <div className="rd-concept">
        {n.kind === 'area' && dom && <p className="muted">{dom.title}</p>}
        <p>{total ? <><span>{t('{pct}% solid', { pct: Math.round(100 * c.solid / total) })}</span> <span>{tn(total, '{n} topic', '{n} topics')}</span></> : t('No topics yet')}</p>
        {total > 0 && <Section title={t('Topics by state')}><ul>{Object.entries(c).filter(([, k]) => k).map(([s, k]) => <li key={s}><State s={STATE_SHAPE[s] ?? 'off'} word={STATE_WORD[s]} /> <span className="muted tabular">{k}</span></li>)}</ul></Section>}
      </div>
    );
  }
  const dom = m.gn.get(n.domain), area = m.gn.get(n.area);
  const mist = new Map(((home.mistakes ?? []) as any[]).map((x) => [x.id, x]));
  const ev = (d.evidence ?? []) as any[], mistakes = (d.mistakes ?? []) as string[], problems = (d.problems ?? []) as any[];
  return (
    <div className="rd-concept" id="rd-concept">
      <div className="rd-status"><State s={STATE_SHAPE[n.state] ?? 'off'} word={stateWord(n.state, n.ai_only)} /><span className="muted">{nextText(n.next_due, m.day)}</span></div>
      {(dom || area) && <p className="muted">{[dom?.title, area?.title].filter(Boolean).join(' › ')}</p>}
      {d.leech && <p>{String(d.leech)}</p>}
      {d.answer_secs != null && <p className="muted">{t('Usually answers in about {n} s', { n: d.answer_secs })}</p>}
      {mistakes.length > 0 && (
        <Section title={t('Open mistakes')}>
          <ul>{mistakes.map((id) => { const x = mist.get(id); return <li key={id}><span aria-hidden="true">⚑</span> {x ? x.title : id}{x && <span className="muted tabular">{` (${x.count}×)`}</span>}</li>; })}</ul>
        </Section>
      )}
      {ev.length > 0 && (
        <Section title={t('Evidence trail')}>
          <ul className="rd-ev">{ev.map((e, i) => {
            const v = VERDICT[e.verdict];
            return (
              <li key={i}>
                <span>{fmtDay(e.day)}</span>
                {v ? <span><span aria-hidden="true">{v[0]}</span><span className="visually-hidden">{v[1]}</span></span> : e.verdict ? <span>{String(e.verdict)}</span> : null}
                {e.item_type && <span>{String(e.item_type)}</span>}
                {e.source && <span>{String(e.source)}</span>}
              </li>
            );
          })}</ul>
        </Section>
      )}
      {([[t('Requires'), d.requires], [t('Required by'), d.required_by]] as [string, string[] | undefined][]).map(([label, ids]) => ids?.length ? (
        <Section key={label} title={label}><div className="rd-chips">{ids.map((id) => <PageChip key={id} m={m} id={id} />)}</div></Section>
      ) : null)}
      {problems.length > 0 && (
        <Section title={t('Problems')}><ul>{problems.map((p, i) => <li key={i}>{String(p.title)}{p.status && <span className="muted">{` ${p.status}`}</span>}</li>)}</ul></Section>
      )}
      {!ev.length && <p className="muted">{t('Nothing checked yet. Ask Chat to quiz you.')}</p>}
    </div>
  );
}

// What the Night shift did with this chat (GET /api/page/from): each item as text with its own Undo.
type Row = { event: string; day: string; kind: string; in_effect: boolean; hubs?: string[]; add?: string[] };
function FromChat({ id, m }: { id: string; m: Model }) {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [err, setErr] = useState<Record<string, string>>({});
  const gen = useRef(0);
  const draw = async () => {
    const g = ++gen.current;
    try {
      const r = await dapi<{ rows?: Row[] }>('/api/page/from?id=' + encodeURIComponent(id));
      if (g === gen.current) setRows(r.rows ?? []);
    } catch { /* the box stays as it was */ }
  };
  useEffect(() => { setRows(null); setErr({}); void draw(); return () => { gen.current++; }; }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  if (rows === null) return null;
  return (
    <section className="rd-from" id="rd-from" aria-labelledby="rd-from-h">
      <h3 id="rd-from-h">{t('From this chat')}</h3>
      {!rows.length ? <p className="muted">{t('Nothing yet. When the Night shift files or links this chat, it shows here with Undo.')}</p> : (
        <ul>{rows.map((r) => {
          const what = r.kind === 'filed' ? t('Filed under {topics}', { topics: (r.hubs ?? []).map((h) => titleOf(m, h)).join(', ') })
            : r.kind === 'linked' ? t('Linked: {pages}', { pages: (r.add ?? []).map((h) => titleOf(m, h)).join(', ') }) : r.kind;
          return (
            <li key={r.event}>
              <span>{what}</span>
              <span className="muted">{t('Night shift, {day}', { day: fmtDay(r.day) })}</span>
              {!r.in_effect && <span className="muted">{t('Undone or changed since')}</span>}
              {r.in_effect && (
                <Btn sm aria-label={t('Undo: {what}', { what })} onClick={async () => {
                  try {
                    await dapi('/api/night/undo', { event: r.event, page: id });
                  } catch (e) { setErr((x) => ({ ...x, [r.event]: (e as Error).message })); return; }
                  toast(t('Undone.'));
                  await draw();
                }}>{t('Undo')}</Btn>
              )}
              {err[r.event] && <span className="muted">{err[r.event]}</span>}
            </li>
          );
        })}</ul>
      )}
    </section>
  );
}

// The live app's page rows carry an excerpt, not the note's text (the home would be most of the notes folder): the reader asks for the text of the page it
// opens (GET /api/home/page), with the line of each linking page that names it. Until it comes the excerpt stands in; a snapshot's row has its body already.
type Text = { id: string; body: string; back: Record<string, string> };
function usePageText(row: Page | undefined): { p: Page | undefined; back: Record<string, string> | undefined } {
  const [got, setGot] = useState<Text | null>(null);
  const need = LIVE && !!row && row.body === undefined;
  useEffect(() => {
    if (!need || !row) return;
    let live = true;
    dapi<{ body: string; back: Record<string, string> }>('/api/home/page?id=' + encodeURIComponent(row.id))
      .then((r) => { if (live) setGot({ id: row.id, body: r.body, back: r.back }); })
      .catch(() => { /* the excerpt stays */ });
    return () => { live = false; };
  }, [need, row]); // eslint-disable-line react-hooks/exhaustive-deps
  const mine = need && row && got?.id === row.id ? got : null; // a refresh of the same page keeps its text on screen until the new one comes
  const p = useMemo(() => (row ? (row.body !== undefined ? row : { ...row, body: mine ? mine.body : row.excerpt ?? '' }) : undefined), [row, mine?.body]); // eslint-disable-line react-hooks/exhaustive-deps
  return { p, back: mine?.back };
}

function PageView({ home, m, p, n, lines }: { home: Home; m: Model; p: Page; n: any; lines?: Record<string, string> }) {
  const opts: MdOptions = useMemo(() => ({ resolve: (id) => m.pages.get(id) ?? null, onOpen: open, self: p.id }), [m, p.id]);
  const back = useMemo(() => backlinks(home, p.id, lines), [home, p.id, lines]);
  const info = useMemo(() => blobInfo(m, p.id), [m, p.id]);
  const props = useMemo(() => propRows(p), [p]);
  const chat = useMemo(() => splitChatHead(String(p.body ?? '')), [p.body]); // the importer's Timeline, When and Who lines are the meta row above
  const shown = (v: any) => ([] as any[]).concat(v).map((x, i) => <span key={i}>{i > 0 && ', '}{mdInline(String(x), opts)}</span>);
  const links = (p.links ?? []) as string[], tags = (p.tags ?? []) as string[];
  const beacons = info.beacons.filter((l) => m.clusters.has(l));
  // a note with its own "Links" list: the chips of the pages it already names would be a second "Links" saying the same
  const own = /^#{1,6}[ \t]*Links[ \t]*$/im.test(chat.body);
  // a concept leads with its own text: the status block follows the body, and its facts (parent, domain, requires) wait in one Details fold
  const concept = n?.kind === 'concept';
  const status = n && (concept || n.kind === 'domain' || n.kind === 'area') ? <Concept home={home} m={m} n={n} /> : null;
  const plain = concept ? [] : props.rows, mine = concept ? [] : props.own;
  const tail = concept ? [...props.rows, ...props.own, ...props.details] : props.details;
  const fold = tail.length > 0 && (
    <details className="rd-fold"><summary>{t('Details')}</summary>
      <table className="rd-props"><tbody>{tail.map(([k, v]) => <tr key={k}><th scope="row">{k}</th><td>{shown(v)}</td></tr>)}</tbody></table>
    </details>
  );
  const more = own ? links.filter((id) => !['[[' + id + ']]', '[[' + id + '|', '[[' + id + '#'].some((k) => chat.body.includes(k))) : links;
  return (
    <>
      {!concept && status}
      {p.summary && <p className="rd-sum" lang={langOf(String(p.summary))}>{String(p.summary)}</p>}
      {tags.length > 0 && (
        <div className="rd-chips" id="rd-tags">{tags.map((tag) => <Chip key={tag} aria-label={t('Show pages tagged {tag} in the Library', { tag })} onClick={() => setTag(tag)}>{'#' + tag}</Chip>)}</div>
      )}
      {(plain.length > 0 || mine.length > 0) && (
        <Section title={t('Properties')}>
          <table className="rd-props"><tbody>
            {plain.map(([k, v]) => <tr key={k}><th scope="row">{k}</th><td>{v}</td></tr>)}
            {mine.map(([k, v]) => <tr key={k}><th scope="row">{k}</th><td>{shown(v)}</td></tr>)}
          </tbody></table>
        </Section>
      )}
      {!concept && fold}
      <div className="md md-box rd-md" id="rd-md" lang={langOf(String(p.body ?? ''))}>{dropTitleH1(md(chat.body, opts), String(p.title))}</div>
      {concept && status}
      {concept && fold}
      {more.length > 0 && <Section title={t('Links')}><div className="rd-chips">{more.map((id) => <PageChip key={id} m={m} id={id} />)}</div></Section>}
      {!back.length ? ( // nothing links here: one folded line, not a heading over an empty box
        <details className="rd-fold"><summary>{t('Backlinks')}</summary><p className="muted">{t('No backlinks: no other page links here yet.')}</p></details>
      ) : (
        <Section title={t('Backlinks')}>
          <ul className="rd-back">{back.map(({ p: from, line }) => (
            <li key={from.id}>
              <Chip onClick={() => open(from.id)}>{from.title}</Chip>
              {line && <span className="muted">{mdInline(line, opts)}</span>}
            </li>
          ))}</ul>
        </Section>
      )}
      {info.similar.length > 0 && (
        <Section title={t('Similar meaning')}><ul id="rd-similar">{info.similar.map((id) => <li key={id}><button type="button" className="linkbtn" onClick={() => open(id)}>{titleOf(m, id)}</button></li>)}</ul></Section>
      )}
      {beacons.length > 0 && (
        <section className="rd-file" id="rd-file" aria-labelledby="rd-file-h">
          <h3 id="rd-file-h">{t('File this chat under…')}</h3>
          <div className="rd-acts">{beacons.map((l) => { const name = m.clusters.get(l)!.title; return <CopyBtn key={l} text={filePrompt(p.id, l)} title={t('Copy: file this chat under {topic}', { topic: name })}>{name}</CopyBtn>; })}</div>
        </section>
      )}
      {LIVE && p.id.startsWith('chat-') && <FromChat id={p.id} m={m} />}
    </>
  );
}

export default function Reader() {
  const { id } = useStore(rd);
  const { home } = useStore(dash);
  const el = useRef<HTMLElement>(null), h2 = useRef<HTMLHeadingElement>(null);
  // it stays mounted for its exit (200 ms, shorter than the 280 ms enter) and shows the page it was on; a key closes it at once
  const last = useRef(id);
  const [leaving, setLeaving] = useState(false);
  if (id != null) last.current = id;
  useEffect(() => {
    if (id != null || last.current == null) return setLeaving(false);
    setLeaving(!keyInput());
    const done = setTimeout(() => { last.current = null; setLeaving(false); }, keyInput() ? 0 : 200);
    return () => clearTimeout(done);
  }, [id]);
  const sid = id ?? (leaving ? last.current : null);
  const m = home ? modelOf(home) : null;
  const row = sid && m ? m.pages.get(sid) : undefined, n = sid && m ? m.gn.get(sid) : undefined;
  const { p, back } = usePageText(row);
  const there = !!(row || n);
  useLayer(id != null, readerBus.close);
  useEffect(() => {
    if (id != null) document.body.dataset.reader = id;
    else delete document.body.dataset.reader;
    return () => { delete document.body.dataset.reader; };
  }, [id]);
  // the page left the store: removed, or private and the server relocked
  useEffect(() => { if (id != null && home && !there) readerBus.gone(); }, [id, home, there]);
  // a newly opened page: the top of its text, and focus on its heading (a live refresh of the same page keeps both)
  useLayoutEffect(() => {
    if (id == null || !there) return;
    el.current?.scrollTo({ top: 0 });
    h2.current?.focus({ preventScroll: true });
  }, [id, there]);
  if (sid == null || !home || !m || !there) return null;
  const lobe = p ? m.clusters.get(p.cluster ?? '') : null, d = p ? String(p.date || p.updated || '') : '';
  const vault = String(home.vault_name ?? '');
  const sw = p ? regionColor(home, p.cluster) : null;
  const head: ChatHead | null = p ? splitChatHead(String(p.body ?? '')).head : null;
  return (
    <aside ref={el} id="reader" className="reader" aria-label={t('Reader')} data-leaving={id == null ? '' : undefined}>
      <div className="rd-head">
        <h2 ref={h2} tabIndex={-1} id="rd-h" lang={langOf(String(p ? p.title : n.title))}>{String(p ? p.title : n.title)}</h2>
        {p && LIVE && <RemoveBtn id={p.id} title={String(p.title)} className="dbtn" side="bottom" done={readerBus.close} />}
        <Tip label={t('Close the reader (Esc)')} side="bottom">
          <button type="button" className="dbtn" aria-label={t('Close the reader (Esc)')} onClick={readerBus.close}><X size={20} strokeWidth={1.75} aria-hidden="true" /></button>
        </Tip>
      </div>
      <div className="rd-meta">
        <span>{p ? typeWord(p) : kindWord(String(n.kind))}</span>
        {p && lobe && <Pill className="chip-region"><TopicDot color={sw} />{lobe.title}</Pill>}
        {d && <span className="tabular">{`${fmtDay(d)} ${d.slice(0, 4)}`}</span>}
        {p?.source && <span>{String(p.source)}</span>}
        {head?.mine && <span>{t('Your messages only')}</span>}
      </div>
      {p && (
        <div className="rd-acts">
          <Btn sm className="rd-btn" onClick={() => showPage(p.id)}><Crosshair {...ico} />{t('Show in brain')}</Btn>
          {typeof p.path === 'string' && vault && <Btn sm variant="ghost" className="rd-btn" id="rd-obsidian" href={obsidianUrl(vault, p.path)}><Gem {...ico} />{t('Open in Obsidian')}</Btn>}
          <CopyBtn text={promptFor(p)} label={t('Copy prompt')} />
        </div>
      )}
      {p ? <PageView home={home} m={m} p={p} n={n} lines={back} /> : <Concept home={home} m={m} n={n} />}
    </aside>
  );
}
