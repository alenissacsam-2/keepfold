import { X } from 'lucide-react';
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { State } from '../../Board';
import { STATE_SHAPE, plural, regionColor } from '../home/model';
import Button from '../../Button';
import { useStore } from '../../store';
import { ApiError, dapi } from '../api';
import { useLayer } from '../layers';
import { filterLibraryLobe, libraryFind } from '../library/lib';
import { rd, readerBus } from '../reader/bus';
import { route } from '../route';
import { LIVE } from '../mode';
import { kindWord } from '../search';
import { dash } from '../store';
import { askAbout, bs, birthOf, choose, chooseSite, clearPick, ctl, focusLobe, nearList } from './host';
import { fmtFull, modelOf, stateOf, stateWord, topPagesOf } from './model';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The inspector: a sheet over the stage's right edge at 1440 and under the stage below 1100, for a picked page or
// website. Note text and site names are text. Esc closes it (the shell's escape stack) and focus returns to the stage.
const monthOf = (d: string) => (/^\d{4}-\d{2}/.test(d) ? new Date(Date.UTC(+d.slice(0, 4), +d.slice(5, 7) - 1, 1)).toLocaleString('en', { month: 'long', year: 'numeric', timeZone: 'UTC' }) : '');

type Site = { days?: string[]; description?: string; searches?: [string, number][]; led?: [string, number][]; titles?: string[]; hubs?: { id: string; title: string }[]; related?: string[] };

function SitePanel({ id, site, priv }: { id: string; site: string; priv: boolean }) {
  const [s, setS] = useState<Site | 'gone' | 'down' | null>(null);
  const { home } = useStore(dash);
  useEffect(() => {
    let live = true;
    setS(null);
    dapi('/api/home/site?site=' + encodeURIComponent(site) + (priv ? '&private=1' : '')).then(
      (r) => { if (live) setS(r); },
      (e) => { if (live) setS(e instanceof ApiError && e.status === 404 ? 'gone' : 'down'); },
    );
    return () => { live = false; };
  }, [id, site, priv]);
  if (s === null) return null;
  if (s === 'gone') return <p className="insp-empty">This website is not in the browsing store any more.</p>;
  if (s === 'down') return <p className="insp-empty">Keepfold is not answering.</p>;
  const m = home ? modelOf(home) : null, days = s.days || [];
  const counted = (title: string, rows: [string, number][]): ReactNode => rows.length > 0 && (
    <><h3>{title}</h3><ul className="insp-list">{rows.map(([t, c], i) => <li key={i}><span>{t}</span> <span className="n tabular">{c}×</span></li>)}</ul></>
  );
  const hubs = (s.hubs || []).filter((h) => m?.pages.has(h.id));
  const rel = (s.related || []).filter((x) => m?.ids.has('site:' + x));
  const recent = days.slice(-60).reverse().map((d) => fmtFull(d)).join(', ');
  return (
    <>
      {days.length > 0 && <p className="insp-sub">First {fmtFull(days[0])}. Last {fmtFull(days[days.length - 1])}.</p>}
      {s.description && <p className="insp-sum">{s.description}</p>}
      <h3>Visit days ({days.length})</h3>
      <p className="insp-sub">{recent + (days.length > 60 ? `, and ${days.length - 60} earlier` : '')}</p>
      {counted('Searched here', s.searches || [])}
      {counted('Searches that led here', s.led || [])}
      {(s.titles || []).length > 0 && <><h3>Pages read</h3><ul className="insp-list">{(s.titles || []).map((t, i) => <li key={i}>{t}</li>)}</ul></>}
      {hubs.length > 0 && <><h3>Topics</h3><div className="insp-chips">{hubs.map((h) => <button key={h.id} type="button" className="chip" onClick={() => choose(h.id)}>{h.title}</button>)}</div></>}
      {rel.length > 0 && <><h3>Related websites</h3><div className="insp-chips">{rel.map((x) => <button key={x} type="button" className="chip" onClick={() => chooseSite('site:' + x)}>{x}</button>)}</div></>}
    </>
  );
}

// A topic: its swatch and name, its pages in the Library, the topics it is most tied to, and its best-linked pages.
function TopicPanel({ id }: { id: string }) {
  const { home } = useStore(dash);
  if (!home) return null;
  const m = modelOf(home), lobes = m.blob?.lobes ?? [], k = lobes.findIndex((x) => x.id === id), l = lobes[k] ?? m.clusters.get(id);
  if (!l) return null;
  const ties = (m.blob?.tracts ?? []).filter((t) => k >= 0 && (t.a === k || t.b === k)).map((t) => ({ l: lobes[t.a === k ? t.b : t.a], n: t.n }))
    .filter((t) => t.l).sort((a, b) => b.n - a.n).slice(0, 5);
  const top = topPagesOf(m, id, 20);
  return (
    <>
      <p className="insp-meta tabular">{plural(l.count, 'page')}</p>
      <div className="insp-acts"><Button variant="secondary" onClick={() => filterLibraryLobe(id)}>Show in Library</Button></div>
      {ties.length > 0 && <><h3>Strongest connections</h3><div className="insp-chips">{ties.map((t) => <button key={t.l.id} type="button" className="chip" aria-label={`${t.l.title}, ${plural(t.n, 'link')}`} onClick={() => focusLobe(t.l.id)}>{t.l.title}</button>)}</div></>}
      <h3>{`Pages (top ${top.length} by links)`}</h3>
      <ul className="insp-list">{top.map((p) => <li key={p.id}><button type="button" className="linkbtn" onClick={(e) => readerBus.open(p.id, e.currentTarget)}>{p.title}</button></li>)}</ul>
    </>
  );
}

export default function Inspector() {
  const { pick, lobePick } = useStore(bs);
  const { id: readerId, via } = useStore(rd);
  const onBrain = useStore(route).current === 'brain'; // the tab stays mounted while hidden: its Esc must not
  const { home, priv } = useStore(dash);
  const close = useCallback(() => {
    const b = bs.get();
    clearPick();
    // the stage's own keys (Esc inside it) take the page back a level themselves; from anywhere else the brain is let go here
    const stage = document.querySelector<HTMLElement>(b.view === '3d' ? '.brain-host [role="application"]' : '.brain-map');
    const c = ctl();
    if (b.view === '3d' && stage && !stage.contains(document.activeElement) && c && c.selected != null) c.back();
    stage?.focus();
  }, []);
  useLayer(!!(pick || lobePick) && onBrain, close);
  if (!home || (!pick && !lobePick)) return null;
  const hidden = readerId != null && via === 'inspector'; // the reader opened from here is the one right-hand sheet
  if (!pick) {
    const t = modelOf(home).clusters.get(lobePick!);
    return (
      <aside className="brain-insp" id="inspector" aria-labelledby="insp-h" hidden={hidden}>
        <div className="insp-head">
          <h2 id="insp-h"><i className="ti-sw" aria-hidden="true" style={{ background: regionColor(home, lobePick) ?? 'var(--color-ink-soft)' }} />{t?.title ?? lobePick}</h2>
          <button type="button" className="dbtn" aria-label="Close" onClick={close}><X size={18} strokeWidth={1.75} aria-hidden="true" /></button>
        </div>
        <TopicPanel id={lobePick!} />
      </aside>
    );
  }
  const m = modelOf(home), p = m.pages.get(pick.id);
  const n = pick.node;
  const title = p ? p.title : String(n?.title ?? pick.id);
  const lobe = p ? m.clusters.get(p.cluster ?? '') : null, sw = p ? regionColor(home, p.cluster) ?? 'var(--color-ink-soft)' : null; // no slot: the map's ink-soft dot
  const st = p && p.kind === 'concept' ? stateOf(m, p.id) : null;
  const born = p ? monthOf(birthOf(m, p.id)) : '';
  const near = p ? nearList(m, p.id, pick.info) : [];
  return (
    <aside className="brain-insp" id="inspector" aria-labelledby="insp-h" hidden={hidden}>
      <div className="insp-head">
        <h2 id="insp-h">{title}</h2>
        <button type="button" className="dbtn" aria-label="Close" onClick={close}><X size={18} strokeWidth={1.75} aria-hidden="true" /></button>
      </div>
      {p ? (
        <>
          <p className="insp-meta">
            {lobe && <span className="insp-topic">{sw && <i className="ti-sw" aria-hidden="true" style={{ background: sw }} />}{lobe.title}</span>}
            <span>{kindWord(p.kind)}</span>
            {st && <State s={STATE_SHAPE[st] ?? 'off'} word={stateWord(st)} />}
          </p>
          <dl className="insp-dl">
            {(p.updated || p.date) && <><dt>Changed</dt><dd>{fmtFull(String(p.updated || p.date))}</dd></>}
            {born && <><dt>Kept in</dt><dd>{born}</dd></>}
            <dt>Links</dt><dd className="tabular">{plural(pick.info.linked.length + pick.info.hiddenLinks, 'link')}</dd>
          </dl>
          <h3>Linked pages</h3>
          {near.length ? <ul className="insp-list">{near.map((id) => <li key={id}><button type="button" className="linkbtn" onClick={() => choose(id)}>{m.pages.get(id)?.title ?? id}</button></li>)}</ul> : <p className="insp-empty">No links.</p>}
          <div className="insp-acts">
            <Button variant="secondary" onClick={(e) => readerBus.open(p.id, e.currentTarget, 'inspector')}>Open</Button>
            <Button variant="secondary" onClick={() => libraryFind(p.title)}>Show in Library</Button>
            {LIVE && <Button variant="secondary" onClick={() => void askAbout(p.title)}>Ask about it</Button>}
          </div>
        </>
      ) : (
        <>
          <p className="insp-meta"><span>Website</span><span>{String(n?.category || 'other').replace(/-/g, ' ')}</span><span>{plural(+(n?.visits ?? 0), 'visit')}</span>{n?.private && <span>Private</span>}</p>
          <SitePanel id={pick.id} site={String(n?.site ?? '')} priv={priv} />
        </>
      )}
    </aside>
  );
}
