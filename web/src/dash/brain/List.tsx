import { useMemo, useState } from 'react';
import { Btn, Chip } from '../../kit';
import { langOf, t, tn } from '../../i18n';
import { useStore } from '../../store';
import { kindWord } from '../search';
import { rowsOf, type BrainData } from './data';
import { fmtFull, stateOf, stateWord } from './model';
import { filterMask, fold, inPreset, PRESETS, sortRows, type Preset, type Sort } from './rules';
import { bk, clearFilters, pick } from './store';
import { keptWords } from './words';

// The List: every cluster and every memory in one table, with the same filter as the map. Presets name a kind; the column
// buttons sort (aria-sort says which). 200 rows, then "Show 200 more". A row picks the memory or cluster and its card opens.
const STEP = 200;
const PRESET_WORD: Record<Preset, string> = {
  all: t('All'), cluster: t('Clusters'), concept: t('Concepts'), note: t('Notes'), project: t('Projects'), decision: t('Decisions'), chat: t('Chats'), person: t('People'),
};
const COLS: [Sort | null, string][] = [['title', t('Name')], [null, t('Cluster')], [null, t('Kind')], ['kept', t('Kept')], ['due', t('Next review')]];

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
      if (r.kind === 'cluster') return !s.tag && !s.state && (!s.cluster || r.id === s.cluster);
      if (s.cluster && r.cluster !== s.cluster) return false;
      const i = k - nc, p = D.pages[i];
      if (s.tag && !((p?.tags ?? []) as string[]).includes(s.tag)) return false;
      return !s.state || (p?.kind === 'concept' && stateOf(D.m, r.id) === s.state);
    });
    return sortRows(keep, s.sort);
  }, [all, hays, D, s.q, s.preset, s.tag, s.state, s.cluster, s.sort]);
  const now = Date.now(), q = s.q.trim();
  const empty = !D.L.n ? t('No memories yet. Run /keepfold learn in Claude to start one.') : q ? t('Nothing matches “{q}”. Clear the filter to see everything.', { q }) : t('Nothing matches. Clear the filter to see everything.');
  return (
    <div className="bk-list">
      <div className="bk-presets" role="group" aria-label={t('Show')}>
        {PRESETS.map((p) => <Chip key={p} selected={s.preset === p} onClick={() => { bk.set({ preset: p }); setShown(STEP); }}>{PRESET_WORD[p]}</Chip>)}
      </div>
      <div className="bk-table k-tile">
        <table>
          <caption className="visually-hidden">{t('Every cluster and memory')}</caption>
          <thead>
            <tr>
              {COLS.map(([by, word]) => (
                <th key={word} scope="col" aria-sort={by && s.sort === by ? 'ascending' : undefined}>
                  {by ? <button type="button" onClick={() => { bk.set({ sort: by }); setShown(STEP); }}>{word}</button> : word}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, shown).map((r) => {
              const isC = r.kind === 'cluster', c = D.clusterAt.get(r.cluster), C = c === undefined ? null : D.L.clusters[c], i = isC ? -1 : D.at.get(r.id) ?? -1;
              return (
                <tr key={`${r.kind}:${r.id}`} data-cluster={isC || undefined} data-picked={s.sel?.id === r.id ? '' : undefined}>
                  <td><button type="button" className="bk-name" lang={langOf(r.title)} onClick={() => pick({ kind: isC ? 'cluster' : 'page', id: r.id })}>{r.title}</button></td>
                  <td>{C && !isC ? <span className="bk-in"><i className="bk-dot" aria-hidden="true" style={{ ['--dot' as string]: `var(--bk-c${C.slot})` }} />{C.title}</span> : ''}</td>
                  <td>{isC ? t('Cluster') : kindWord(D.pages[i]?.kind ?? r.kind)}{!isC && r.kind === 'concept' && stateOf(D.m, r.id) ? ` · ${stateWord(stateOf(D.m, r.id))}` : ''}</td>
                  <td className="t-data">{isC ? tn(r.n, '{n} memory', '{n} memories') : i >= 0 ? keptWords(D, i, now) : ''}</td>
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
