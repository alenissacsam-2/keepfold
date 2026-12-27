import { ChevronDown, ChevronsUpDown, ChevronUp } from 'lucide-react';
import { useMemo, useState } from 'react';
import { Btn, Chip, Icon } from '../../kit';
import { langOf, t, tn } from '../../i18n';
import { useStore } from '../../store';
import Notices from '../Notices';
import { kindWord } from '../search';
import { rowsOf, type BrainData } from './data';
import { aiOnlyOf, fmtFull, stateOf, stateWord } from './model';
import { agoOf, filterMask, fold, inPreset, PRESETS, sortRows, type Preset, type Sort } from './rules';
import { bk, clearFilters, pick } from './store';
import { agoText, keptWords } from './words';

// The List: every cluster and every memory in one table, with the same filter as the map. Presets name a kind; the column
// buttons sort (aria-sort says which). 200 rows, then "Show 200 more". A row picks the memory or cluster and its card opens.
const STEP = 200;
const PRESET_WORD: Record<Preset, string> = {
  all: t('All'), cluster: t('Clusters'), concept: t('Concepts'), note: t('Notes'), project: t('Projects'), decision: t('Decisions'), chat: t('Chats'), person: t('People'),
};
const COLS: [Sort | null, string][] = [['title', t('Name')], [null, t('Cluster')], [null, t('Kind')], ['kept', t('Kept')], ['due', t('Next review')]];
// the Clusters tab has no Cluster or Kind to show, and a cluster has no next review: it shows what a cluster has
const CLUSTER_COLS: [Sort, string][] = [['title', t('Name')], ['size', t('Memories')], ['due', t('Due')], ['kept', t('Last kept')]];
// the order a column sorts in: newest kept and biggest first, the rest from the top; the chevron and aria-sort say it
const DESCENDING: Sort[] = ['kept', 'size'];

export default function List({ D }: { D: BrainData }) {
  const s = useStore(bk);
  const [shown, setShown] = useState(STEP);
  const all = useMemo(() => rowsOf(D), [D]);
  const hays = useMemo(() => [...D.L.clusters.map((c) => fold(c.title)), ...D.hay], [D]);
  const rows = useMemo(() => {
    const m = filterMask(s.q, hays), nc = D.L.clusters.length;
    const keep = all.filter((r, k) => {
      if (m && !m[k]) return false;
      if (!inPreset(r, s.preset)) return false;
      if (r.kind === 'cluster' && s.preset === 'all') return false; // clusters have their own tab
      if (r.kind === 'cluster') return !s.tag && !s.state && (!s.cluster || r.id === s.cluster);
      if (s.cluster && r.cluster !== s.cluster) return false;
      const i = k - nc, p = D.pages[i];
      if (s.tag && !((p?.tags ?? []) as string[]).includes(s.tag)) return false;
      return !s.state || (p?.kind === 'concept' && stateOf(D.m, r.id) === s.state);
    });
    return sortRows(keep, s.sort, s.preset === 'cluster');
  }, [all, hays, D, s.q, s.preset, s.tag, s.state, s.cluster, s.sort]);
  const now = Date.now(), q = s.q.trim(), clusters = s.preset === 'cluster', cols = clusters ? CLUSTER_COLS : COLS;
  const empty = !D.L.n ? t('No memories yet. Run /keepfold learn in Claude to start one.') : q ? t('Nothing matches “{q}”. Clear the filter to see everything.', { q }) : t('Nothing matches. Clear the filter to see everything.');
  return (
    <div className="bk-list">
      <div className="bk-presets" role="group" aria-label={t('Show')}>
        {PRESETS.map((p) => <Chip key={p} selected={s.preset === p} onClick={() => { bk.set({ preset: p }); setShown(STEP); }}>{PRESET_WORD[p]}</Chip>)}
        <Notices inline />
      </div>
      <div className="bk-table k-tile">
        <table>
          <caption className="visually-hidden">{clusters ? t('Every cluster') : t('Every memory')}</caption>
          <thead>
            <tr>
              {cols.map(([by, word]) => {
                const on = !!by && s.sort === by;
                return (
                  <th key={word} scope="col" aria-sort={on ? (DESCENDING.includes(by) ? 'descending' : 'ascending') : undefined}>
                    {by ? <button type="button" className="bk-sort" onClick={() => { bk.set({ sort: by }); setShown(STEP); }}>{word}<Icon icon={on ? (DESCENDING.includes(by) ? ChevronDown : ChevronUp) : ChevronsUpDown} size={14} /></button> : word}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, shown).map((r) => {
              const isC = r.kind === 'cluster', c = D.clusterAt.get(r.cluster), C = c === undefined ? null : D.L.clusters[c], i = isC ? -1 : D.at.get(r.id) ?? -1;
              const name = <td><button type="button" className="bk-name" lang={langOf(r.title)} onClick={() => pick({ kind: isC ? 'cluster' : 'page', id: r.id })}>{r.title}</button></td>;
              if (clusters) {
                return (
                  <tr key={r.id} data-cluster data-picked={s.sel?.id === r.id ? '' : undefined}>
                    {name}
                    <td className="t-data">{r.n}</td>
                    <td className="t-data">{r.dn ? r.dn : '—'}</td>
                    <td className="t-data">{r.kept ? agoText(agoOf(Date.parse(r.kept), r.kept.slice(0, 10), now, D.m.day)) : '—'}</td>
                  </tr>
                );
              }
              return (
                <tr key={`${r.kind}:${r.id}`} data-cluster={isC || undefined} data-picked={s.sel?.id === r.id ? '' : undefined}>
                  {name}
                  <td>{C && !isC ? <span className="bk-in"><i className="bk-dot" aria-hidden="true" style={{ ['--dot' as string]: `var(--bk-c${C.slot})` }} />{C.title}</span> : '—'}</td>
                  <td>{isC ? tn(r.n, 'Cluster, {n} memory', 'Cluster, {n} memories') : kindWord(D.pages[i]?.kind ?? r.kind)}{!isC && r.kind === 'concept' && stateOf(D.m, r.id) ? `, ${stateWord(stateOf(D.m, r.id), aiOnlyOf(D.m, r.id))}` : ''}</td>
                  <td className="t-data">{isC ? (r.kept ? agoText(agoOf(Date.parse(r.kept), r.kept.slice(0, 10), now, D.m.day)) : '—') : i >= 0 ? keptWords(D, i, now) : ''}</td>
                  <td className="t-data">{r.due ? fmtFull(r.due) : '—'}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {!rows.length && <p className="bk-empty">{empty}{(q || s.state || s.tag || s.cluster || s.preset !== 'all') && <> <Btn sm onClick={clearFilters}>{t('Clear the filter')}</Btn></>}</p>}
        {rows.length > shown && <p className="bk-more"><Btn onClick={() => setShown((n) => n + STEP)}>{t('Show 200 more')}</Btn><span className="t-data">{t('{n} more', { n: rows.length - shown })}</span></p>}
      </div>
    </div>
  );
}
