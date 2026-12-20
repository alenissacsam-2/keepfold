import { Search, X } from 'lucide-react';
import { Chip, Icon, Pill, Seg } from '../../kit';
import { t, tn } from '../../i18n';
import { useStore } from '../../store';
import type { BrainData } from './data';
import { stateWord } from './model';
import { bk, clearFilters, setFilter, setView, type View } from './store';

// The top of the page: the title with real counts, the filter ("/" focuses it, Esc clears it), the Map and List switch,
// and a quiet chip with how many concepts are due. Ctrl K is never bound here: it opens the sidebar's search.
export default function Bar({ D }: { D: BrainData }) {
  const s = useStore(bk);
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
          <Icon icon={Search} size={18} />
          <input
            id="bk-filter" type="search" autoComplete="off" spellCheck={false} placeholder={t('Filter your brain…')} aria-label={t('Filter your brain')} aria-keyshortcuts="/"
            value={s.q} onChange={(e) => setFilter(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setFilter(''); e.currentTarget.blur(); } }}
          />
          <kbd aria-hidden="true">/</kbd>
        </label>
        <div className="bk-row">
          {active.length > 0 && (
            <Chip selected icon={X} aria-label={t('Clear the filter: {what}', { what: active.join(', ') })} onClick={clearFilters}>{active.join(' · ')}</Chip>
          )}
          {due > 0 && <Pill className="bk-due">{t('{n} due', { n: due })}</Pill>}
          <div className="bk-seg k-glass">
            <Seg label={t('View')} value={s.view} onChange={(v) => setView(v as View)} items={[{ id: 'map', label: t('Map') }, { id: 'list', label: t('List') }]} />
          </div>
        </div>
      </div>
    </div>
  );
}
