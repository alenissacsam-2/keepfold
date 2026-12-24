import { X } from 'lucide-react';
import { useLayoutEffect, useMemo, useState } from 'react';
import { Btn, Icon } from '../../kit';
import { langOf, t, tn } from '../../i18n';
import { useStore } from '../../store';
import { DUR, keyInput } from '../../motion';
import { copyText } from '../copy';
import { readerBus } from '../reader/bus';
import { kindWord } from '../search';
import type { BrainData } from './data';
import { aiOnlyOf, stateOf, stateWord, fmtFull } from './model';
import { bk, openCluster, pick, unpick, type Sel } from './store';
import { agoText, keptAgo, keptWords } from './words';

// The card at the right (a sheet above the tab bar on a phone): a cluster with its recent memories and the clusters it is tied to,
// or one memory. Every title is text. "Review N now" is the screen's one accent button; the review itself runs in an AI app, so it copies the command.
const dot = (slot: number) => ({ ['--dot' as string]: `var(--bk-c${slot})` });
const RECENT = 4;

function ClusterCard({ D, c }: { D: BrainData; c: number }) {
  const C = D.L.clusters[c], due = D.due[c], now = Date.now();
  const recent = useMemo(() => {
    const at = (i: number) => Math.max(isNaN(D.L.kept[i]) ? 0 : D.L.kept[i], Date.parse(String(D.pages[i]?.updated || D.pages[i]?.date || '')) || 0);
    const idx: number[] = [];
    for (let i = 0; i < D.L.n; i++) if (D.L.cl[i] === c) idx.push(i);
    return idx.sort((a, b) => at(b) - at(a)).slice(0, RECENT);
  }, [D, c]);
  return (
    <>
      <div className="bk-card-head">
        <i className="bk-dot" aria-hidden="true" style={dot(C.slot)} />
        <h2 id="bk-card-h" className="t-title bk-card-h" lang={langOf(C.title)}>{C.title}</h2>
      </div>
      <p className="bk-card-meta">{tn(C.n, '{n} memory', '{n} memories')}{due > 0 && <>, {t('{n} due now', { n: due })}</>}</p>
      <p className="t-label bk-label">{t('Recent')}</p>
      <ul className="bk-recent">
        {recent.map((i) => {
          const a = keptAgo(D, i, now), ago = agoText(a), fresh = a.unit === 'now';
          return (
            <li key={D.L.ids[i]}>
              <button type="button" className="bk-recent-row" onClick={() => pick({ kind: 'page', id: D.L.ids[i] })}>
                <span lang={langOf(String(D.pages[i]?.title))}>{D.pages[i]?.title}</span>
                <em data-now={fresh || undefined}>{ago}</em>
              </button>
            </li>
          );
        })}
      </ul>
      {D.links[c].length > 0 && (
        <>
          <p className="t-label bk-label">{t('Linked to')}</p>
          <div className="bk-links">
            {D.links[c].map((l) => {
              const o = D.L.clusters[l.c];
              return <button key={o.id} type="button" className="bk-link" onClick={() => pick({ kind: 'cluster', id: o.id })}><i className="bk-dot" aria-hidden="true" style={dot(o.slot)} /><span lang={langOf(o.title)}>{o.title}</span></button>;
            })}
          </div>
        </>
      )}
      <div className="bk-acts">
        {due > 0 && <Btn variant="primary" data-sound="keep" aria-describedby="bk-review-note" onClick={() => void copyText('/keepfold review')}>{t('Start review')}</Btn>}
        <Btn onClick={() => openCluster(C.id)}>{t('Open')}</Btn>
      </div>
      {due > 0 && <p id="bk-review-note" className="bk-note">{t('Copies /keepfold review')}</p>}
    </>
  );
}

function PageCard({ D, i }: { D: BrainData; i: number }) {
  const p = D.pages[i]!, c = D.L.cl[i], C = c >= 0 ? D.L.clusters[c] : null, st = p.kind === 'concept' ? stateOf(D.m, p.id) : null;
  const next = p.kind === 'concept' ? D.m.gn.get(p.id)?.next_due : null;
  const near = ((p.links ?? []) as string[]).filter((l) => D.at.has(l) && l !== p.id).slice(0, 5);
  return (
    <>
      <div className="bk-card-head">
        <h2 id="bk-card-h" className="t-title bk-card-h" lang={langOf(String(p.title))}>{p.title}</h2>
      </div>
      <p className="bk-card-meta">
        {C && <button type="button" className="bk-link" onClick={() => pick({ kind: 'cluster', id: C.id })}><i className="bk-dot" aria-hidden="true" style={dot(C.slot)} /><span lang={langOf(C.title)}>{C.title}</span></button>}
        <span>{kindWord(p.kind)}</span>{st && <span>{stateWord(st, aiOnlyOf(D.m, p.id))}</span>}
      </p>
      <dl className="bk-dl">
        <dt>{t('Kept')}</dt><dd>{keptWords(D, i, Date.now())}</dd>
        {next && <><dt>{t('Next review')}</dt><dd>{fmtFull(String(next))}</dd></>}
      </dl>
      {near.length > 0 && (
        <>
          <p className="t-label bk-label">{t('Linked pages')}</p>
          <ul className="bk-recent">
            {near.map((id) => <li key={id}><button type="button" className="bk-recent-row" onClick={() => pick({ kind: 'page', id })}><span lang={langOf(String(D.m.pages.get(id)?.title))}>{D.m.pages.get(id)?.title}</span></button></li>)}
          </ul>
        </>
      )}
      <div className="bk-acts"><Btn onClick={(e) => readerBus.open(p.id, e.currentTarget)}>{t('Open')}</Btn></div>
    </>
  );
}

function SiteCard({ title, words }: { title: string; words: string[] }) {
  return (
    <>
      <div className="bk-card-head">
        <h2 id="bk-card-h" className="t-title bk-card-h" lang={langOf(title)}>{title}</h2>
      </div>
      <p className="bk-card-meta">{words.map((w) => <span key={w}>{w}</span>)}</p>
    </>
  );
}

/** The card as it is now, or as it was until it has left: closing plays a short exit (brain.css, data-leaving) before the card goes. A key closes it at once. */
function useLeaving(sel: Sel): { shown: Sel; leaving: boolean } {
  const [held, setHeld] = useState<Sel>(sel);
  useLayoutEffect(() => {
    if (sel) { setHeld(sel); return; }
    if (!held) return;
    if (keyInput()) { setHeld(null); return; }
    const id = setTimeout(() => setHeld(null), DUR.sheetOut + 20);
    return () => clearTimeout(id);
  }, [sel, held]);
  return { shown: sel ?? held, leaving: !sel && !!held };
}

export default function Drawer({ D }: { D: BrainData }) {
  const { shown: sel, leaving } = useLeaving(useStore(bk).sel);
  if (!sel) return null;
  const gone = leaving ? { 'data-leaving': '', inert: true } : {};
  if (sel.kind === 'site') {
    return (
      <aside className="bk-card k-tile" id="bk-drawer" aria-labelledby="bk-card-h" {...gone}>
        <button type="button" className="bk-x" aria-label={t('Close')} onClick={unpick}><Icon icon={X} size={18} /></button>
        <SiteCard title={sel.title} words={sel.words} />
      </aside>
    );
  }
  const c = sel.kind === 'cluster' ? D.clusterAt.get(sel.id) : undefined, i = sel.kind === 'page' ? D.at.get(sel.id) : undefined;
  if (c === undefined && i === undefined) return null;
  return (
    <aside className="bk-card k-tile" id="bk-drawer" aria-labelledby="bk-card-h" {...gone}>
      <button type="button" className="bk-x" aria-label={t('Close')} onClick={unpick}><Icon icon={X} size={18} /></button>
      {c !== undefined ? <ClusterCard D={D} c={c} /> : <PageCard D={D} i={i!} />}
    </aside>
  );
}
