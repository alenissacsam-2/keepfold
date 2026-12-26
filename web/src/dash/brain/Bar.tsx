import { ListFilter, Aperture, X } from 'lucide-react';
import { useRef, useState } from 'react';
import { Chip, Icon, Seg } from '../../kit';
import Tip from '../../Tip';
import { t, tn } from '../../i18n';
import { useStore } from '../../store';
import { PrivateToggle } from '../Notices';
import type { BrainData } from './data';
import { useGlide } from './glide';
import { useHits } from './hits';
import LookMenu from './LookMenu';
import { stateWord } from './model';
import { bk, choicesOf, clearFilters, is3d, setFilter, setView, toggleLayer, toggleLens, viewOf, type View } from './store';

// The top of the page: the title with real counts at the left, and one row of tools at the right in two groups with a hairline between (6 px inside a group, 14 between).
// The first group is what you look at and its status: the filter, a chip with how many concepts are due now (an ember dot; in all clusters: "due now" is the one wording for every
// concept whose review has come, on Brain, its cards and the paths; Home's "Due today" counts the day's plan, a smaller thing), the private eye, the Memory lens and the Look menu
// (which also holds the slice and the topics kept off the stage). The second is the view switch alone, pinned right (Brain, Galaxy, List; the Map and List where there is no 3D).
// The full view is not here: it is the stage dock's one button (StageRail.tsx). The row is one line of 46 px, so it ends above the card's top and nothing here ever dodges the card.
// The filter ("/" focuses it, Esc clears it; a funnel, not a magnifier: the sidebar's search is the only one) is a round button until it is used: it opens leftwards from its own
// place into the free space beside the title (a clip and the funnel gliding across it, bk-filter in brain.css; nothing re-lays out), and folds back when empty and left. With a filter on it stays a pressed button,
// and a chip in the row says what it is.
// Ctrl K is never bound here: it opens the sidebar's search. In the map and the 3D views the filter says how many memories match.
// Anything a click moves (a chip arriving, the row wrapping) glides to its new place (glide.ts).
const WORD: Record<View, () => string> = { brain: () => t('Brain'), galaxy: () => t('Galaxy'), map: () => t('Map'), list: () => t('List') };

export default function Bar({ D }: { D: BrainData }) {
  const s = useStore(bk);
  const top = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false); // the filter has focus: it is open
  useGlide(top);
  const hits = useHits(D), matches = s.q.trim() && hits ? hits.reduce((a, b) => a + b, 0) : -1, list = viewOf(s) === 'list';
  const memories = D.L.n, clusters = D.L.clusters.length, due = D.due.reduce((a, b) => a + b, 0);
  const active = [s.q.trim() && `\u201c${s.q.trim()}\u201d`, s.state && stateWord(s.state), s.tag && `#${s.tag}`, s.cluster && D.m.clusters.get(s.cluster)?.title].filter(Boolean) as string[];
  return (
    <div className="bk-top" ref={top}>
      <div className="bk-title" data-glide="title">
        <h1 id="h-brain" tabIndex={-1} className="t-display bk-h1">{t('Your brain')}</h1>
        <p className="bk-sub">{t('{memories} in {clusters}', { memories: tn(memories, '{n} memory', '{n} memories'), clusters: tn(clusters, '{n} cluster', '{n} clusters') })}</p>
      </div>
      <div className="bk-tools">
        <div className="bk-row">
          <div className="bk-fslot">
            <label
              className="bk-filter" data-glide="filter" data-open={open ? '' : undefined} data-on={s.q.trim() ? '' : undefined}
              onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}
            >
              <span className="bk-fbox k-glass">
                <span className="bk-ficon" aria-hidden="true"><Icon icon={ListFilter} size={18} /></span>
                <input
                  id="bk-filter" type="search" autoComplete="off" spellCheck={false} placeholder={list ? t('Filter memories…') : t('Filter the map…')} aria-label={list ? t('Filter memories') : t('Filter the map')} aria-keyshortcuts="/"
                  value={s.q} onChange={(e) => setFilter(e.target.value)}
                  onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); setFilter(''); e.currentTarget.blur(); } }}
                />
                {matches >= 0 && !list && <span className="bk-matches t-data" role="status">{tn(matches, '{n} match', '{n} matches')}</span>}
              </span>
            </label>
          </div>
          {active.length > 0 && (
            <Chip selected icon={X} data-glide="active" aria-label={t('Clear the filter: {what}', { what: active.join(', ') })} onClick={clearFilters}>{active.join(' · ')}</Chip>
          )}
          {due > 0 && <Tip label={t('Every concept due today or earlier, in all clusters')} side="bottom" delay={200}><Chip className="bk-due" data-glide="due" selected={s.layer === 'due'} onClick={() => toggleLayer('due')}><i className="bk-due-dot" aria-hidden="true" />{t('{n} due now', { n: due })}</Chip></Tip>}
          <PrivateToggle eye />
          {is3d(s) && <Tip label={t('Memory lens (R)')} side="bottom" delay={200}><button type="button" className="k-chip bk-hbtn" aria-pressed={s.lens} aria-label={t('Memory lens')} aria-keyshortcuts="R" onClick={toggleLens}><Icon icon={Aperture} size={18} /></button></Tip>}
          {!list && <LookMenu D={D} />}
        </div>
        <span className="bk-sep" aria-hidden="true" />
        <div className="bk-seg k-glass" data-glide="view">
          <Seg label={t('View')} value={viewOf(s)} onChange={(v) => setView(v as View)} items={choicesOf(s.can3d).map((id) => ({ id, label: WORD[id]() }))} />
        </div>
      </div>
    </div>
  );
}
