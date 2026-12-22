import { ListFilter, X } from 'lucide-react';
import { Chip, Icon, Seg } from '../../kit';
import Tip from '../../Tip';
import { t, tn } from '../../i18n';
import { useStore } from '../../store';
import { PrivateToggle } from '../Notices';
import type { BrainData } from './data';
import { useHits } from './hits';
import { stateWord } from './model';
import { bk, choicesOf, clearFilters, setFilter, setView, toggleLayer, viewOf, type View } from './store';

// The top of the page: the title with real counts, the filter ("/" focuses it, Esc clears it; a funnel, not a magnifier: the sidebar's search is the only one), the view switch (Brain, Galaxy, List; the Map
// and List where there is no 3D), the private lock, and a quiet chip with how many concepts are due now, in all clusters ("due now" is the one wording for every concept whose review has come, on Brain, its cards and the paths; Home's "Due today" counts the day's plan, a smaller thing).
// Ctrl K is never bound here: it opens the sidebar's search. In the map and the 3D views the filter says how many memories match.
const WORD: Record<View, () => string> = { brain: () => t('Brain'), galaxy: () => t('Galaxy'), map: () => t('Map'), list: () => t('List') };

export default function Bar({ D }: { D: BrainData }) {
  const s = useStore(bk);
  const hits = useHits(D), matches = s.q.trim() && hits ? hits.reduce((a, b) => a + b, 0) : -1, list = viewOf(s) === 'list';
  const memories = D.L.n, clusters = D.L.clusters.length, due = D.due.reduce((a, b) => a + b, 0);
  const active = [s.state && stateWord(s.state), s.tag && `#${s.tag}`, s.cluster && D.m.clusters.get(s.cluster)?.title].filter(Boolean) as string[];
  return (
    <div className="bk-top">
      <div className="bk-title">
        <h1 id="h-brain" tabIndex={-1} className="t-display bk-h1">{t('Your brain')}</h1>
        <p className="bk-sub">{t('{memories} in {clusters}', { memories: tn(memories, '{n} memory', '{n} memories'), clusters: tn(clusters, '{n} cluster', '{n} clusters') })}</p>
      </div>
      <div className="bk-tools">
        <label className="bk-filter k-glass">
          <Icon icon={ListFilter} size={18} />
          <input
            id="bk-filter" type="search" autoComplete="off" spellCheck={false} placeholder={list ? t('Filter memories…') : t('Filter the map…')} aria-label={list ? t('Filter memories') : t('Filter the map')} aria-keyshortcuts="/"
            value={s.q} onChange={(e) => setFilter(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setFilter(''); e.currentTarget.blur(); } }}
          />
          {matches >= 0 && !list && <span className="bk-matches t-data" role="status">{tn(matches, '{n} match', '{n} matches')}</span>}
        </label>
        <div className="bk-row">
          {active.length > 0 && (
            <Chip selected icon={X} aria-label={t('Clear the filter: {what}', { what: active.join(', ') })} onClick={clearFilters}>{active.join(' · ')}</Chip>
          )}
          <PrivateToggle />
          {due > 0 && <Tip label={t('Every concept due today or earlier, in all clusters')} side="bottom"><Chip className="bk-due" selected={s.layer === 'due'} onClick={() => toggleLayer('due')}>{t('{n} due now', { n: due })}</Chip></Tip>}
          <div className="bk-seg k-glass">
            <Seg label={t('View')} value={viewOf(s)} onChange={(v) => setView(v as View)} items={choicesOf(s.can3d).map((id) => ({ id, label: WORD[id]() }))} />
          </div>
        </div>
      </div>
    </div>
  );
}
