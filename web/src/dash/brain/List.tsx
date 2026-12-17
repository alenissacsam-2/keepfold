import { useMemo, useState } from 'react';
import { State } from '../../Board';
import { STATE_SHAPE, regionColor } from '../home/model';
import { useStore } from '../../store';
import { langOf, t } from '../../i18n';
import { kindWord } from '../search';
import { dash } from '../store';
import { bf, bs, setFind, showInBrain } from './host';
import { fmtFull, kindGroup, modelOf, STATES, stateWord, touchedOf } from './model';

// The List: the pages in a real table, the most linked first, sortable by a column (a button in its th, with
// aria-sort). In the Galaxy's turn the default order is by topic (the brain's topic order), then last touched, newest
// first, until a column is chosen. 200 rows, then "Show 200 more". The filters of the rail apply here too.
type Key = 'page' | 'topic' | 'kind' | 'state' | 'links' | 'next';
const COLS: [Key, string][] = [['page', t('Page')], ['topic', t('Topic')], ['kind', t('Kind')], ['state', t('State')], ['links', t('Links')], ['next', t('Next refresh')]];
const STEP = 200;

export default function List() {
  const { home } = useStore(dash);
  const f = useStore(bf);
  const [picked, setPicked] = useState<{ k: Key; dir: 1 | -1 } | null>(null);
  const galaxy = useStore(bs).engineView === 'galaxy';
  const sort = picked ?? (galaxy ? null : { k: 'links' as Key, dir: -1 as const });
  const [shown, setShown] = useState(STEP);
  const m = home ? modelOf(home) : null;
  const rows = useMemo(() => {
    if (!m) return [];
    const kept = m.home.pages.filter((p) => f.kinds.has(kindGroup(p)) && (p.kind !== 'concept' || f.states.has(m.gn.get(p.id)?.state ?? '')) && (!f.hits || f.hits.has(p.id)));
    if (!sort) {
      const at = new Map(m.blob ? m.blob.lobes.map((l, i) => [l.id, i]) : []);
      const lobeAt = (p: { cluster?: string | null }) => at.get(p.cluster ?? '') ?? at.size;
      return kept.sort((a, b) => lobeAt(a) - lobeAt(b) || (touchedOf(a) < touchedOf(b) ? 1 : touchedOf(a) > touchedOf(b) ? -1 : 0) || String(a.title).localeCompare(String(b.title)));
    }
    const topic = (p: { cluster?: string | null }) => m.clusters.get(p.cluster ?? '')?.title ?? '';
    const val = (p: any): string | number => {
      switch (sort.k) {
        case 'topic': return topic(p).toLowerCase();
        case 'kind': return kindWord(p.kind).toLowerCase();
        case 'state': return STATES.indexOf((m.gn.get(p.id)?.state ?? 'zz') as never);
        case 'links': return m.deg.get(p.id) || 0;
        case 'next': return m.gn.get(p.id)?.next_due || '9999';
        default: return String(p.title).toLowerCase();
      }
    };
    return kept
      .map((p) => ({ p, v: val(p) }))
      .sort((a, b) => ((a.v < b.v ? -1 : a.v > b.v ? 1 : 0) * sort.dir) || String(a.p.title).localeCompare(String(b.p.title)))
      .map((x) => x.p);
  }, [m, f, sort?.k, sort?.dir]);
  if (!m) return null;
  const q = f.q.trim();
  const empty = !m.home.pages.length ? t('No pages yet. Run /keepfold learn in Claude to start one.') : q ? t('No pages match "{q}". Clear the search, or turn a kind or state back on.', { q }) : t('No pages match. Turn a kind or state back on.');
  return (
    <div className="brain-list" id="table">
      <table>
        <caption>{sort ? t('Most linked') : t('By topic, then last touched')}</caption>
        <thead>
          <tr>
            {COLS.map(([k, word]) => (
              <th key={k} scope="col" aria-sort={sort && sort.k === k ? (sort.dir > 0 ? 'ascending' : 'descending') : undefined}>
                <button type="button" onClick={() => { setPicked(sort && sort.k === k ? { k, dir: sort.dir > 0 ? -1 : 1 } : { k, dir: k === 'links' ? -1 : 1 }); setShown(STEP); }}>{word}</button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, shown).map((p) => {
            const lobe = m.clusters.get(p.cluster ?? ''), st = p.kind === 'concept' ? m.gn.get(p.id)?.state ?? null : null, nx = m.gn.get(p.id)?.next_due;
            return (
              <tr key={p.id}>
                <td><button type="button" className="linkbtn" lang={langOf(String(p.title))} onClick={() => void showInBrain(p.id)}>{p.title}</button></td>
                <td>{lobe ? <span className="insp-topic"><i className="ti-sw" aria-hidden="true" style={{ background: regionColor(m.home, p.cluster) ?? 'var(--color-ink-soft)' }} />{lobe.title}</span> : ''}</td>
                <td>{kindWord(p.kind)}</td>
                <td>{st ? <State s={STATE_SHAPE[st] ?? 'off'} word={stateWord(st)} /> : ''}</td>
                <td className="tabular">{(m.deg.get(p.id) || 0).toLocaleString('en')}</td>
                <td className="tabular">{nx ? fmtFull(String(nx)) : '—'}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {!rows.length && <p className="hempty">{empty}{q && m.home.pages.length > 0 && <> <button type="button" className="btn btn-secondary" onClick={() => setFind('')}>{t('Clear search')}</button></>}</p>}
      {rows.length > shown && (
        <p className="brain-more">
          <button type="button" className="btn btn-secondary" onClick={() => setShown((n) => n + STEP)}>{t('Show 200 more')}</button>
          <span className="tabular">{t('{n} more', { n: rows.length - shown })}</span>
        </p>
      )}
    </div>
  );
}
