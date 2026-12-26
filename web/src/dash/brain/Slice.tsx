import { Seg } from '../../kit';
import { langOf, t } from '../../i18n';
import { useStore } from '../../store';
import type { BrainData } from './data';
import { bk, setSlab, toggleHidden, type Slab } from './store';

// The Look menu's last section (it was the dock's sliders button): a slicing slab that keeps one band of the brain bright (the rest nearly gone), and the topics kept off the stage
// for a shared screen, folded under their own summary (a long list). Neither is kept past a page load: hiding is for now, and a slab left on would look like missing memories.
const AXES: { id: string; word: () => string; axis: 0 | 1 | 2 | null }[] = [
  { id: 'off', word: () => t('Off'), axis: null }, { id: 'front', word: () => t('Front'), axis: 2 },
  { id: 'side', word: () => t('Side'), axis: 0 }, { id: 'top', word: () => t('Top'), axis: 1 },
];
const idOf = (s: Slab) => AXES.find((a) => a.axis === (s ? s.axis : null))!.id;

export default function Slice({ D }: { D: BrainData }) {
  const { slab, hide } = useStore(bk);
  const topics = [...D.L.clusters].sort((a, b) => b.n - a.n);
  return (
    <div className="bk-slice">
      <div className="bk-lrow" data-row="slice">
        <span className="t-label bk-lrow-l" id="bk-l-slice">{t('Slice')}</span>
        <Seg label={t('Slice')} value={idOf(slab)} onChange={(id) => { const a = AXES.find((x) => x.id === id)!; setSlab(a.axis === null ? null : { axis: a.axis, pos: slab?.pos ?? 0.5 }); }} items={AXES.map((a) => ({ id: a.id, label: a.word() }))} />
      </div>
      {slab && <input className="bk-slab" type="range" min={0} max={100} value={Math.round(slab.pos * 100)} aria-label={t('Slice position')} onChange={(e) => setSlab({ axis: slab.axis, pos: Number(e.target.value) / 100 })} />}
      {topics.length > 0 && (
        <details className="bk-hide-det" open={hide.length > 0 || undefined}>
          <summary className="t-label bk-hide-lab">{t('Hide topics')}{hide.length > 0 && <em>{hide.length}</em>}</summary>
          <ul className="bk-hide" aria-label={t('Hide topics')}>
            {topics.map((c) => (
              <li key={c.id}>
                <label><input type="checkbox" checked={hide.includes(c.id)} onChange={() => toggleHidden(c.id)} /><span lang={langOf(c.title)}>{c.title}</span></label>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
