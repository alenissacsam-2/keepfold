import { Popover } from '@base-ui/react/popover';
import { SlidersHorizontal } from 'lucide-react';
import { useState } from 'react';
import { Icon, Seg } from '../../kit';
import Tip from '../../Tip';
import { langOf, t } from '../../i18n';
import { useStore } from '../../store';
import type { BrainData } from './data';
import { bk, setSlab, toggleHidden, type Slab } from './store';

// The stage's second menu (beside the look quality): a slicing slab that keeps one band of the brain bright (the rest nearly gone), and the topics kept off the stage
// for a shared screen. Neither is kept past a page load: hiding is for now, and a slab left on would look like missing memories.
const AXES: { id: string; word: () => string; axis: 0 | 1 | 2 | null }[] = [
  { id: 'off', word: () => t('Off'), axis: null }, { id: 'front', word: () => t('Front'), axis: 2 },
  { id: 'side', word: () => t('Side'), axis: 0 }, { id: 'top', word: () => t('Top'), axis: 1 },
];
const idOf = (s: Slab) => AXES.find((a) => a.axis === (s ? s.axis : null))!.id;

export default function ViewMenu({ D, side = 'top' }: { D: BrainData; side?: 'top' | 'left' }) {
  const { slab, hide } = useStore(bk);
  const [stage, setStage] = useState<HTMLElement | null>(null); // the menu opens inside the stage, so it wears the stage's night
  const topics = [...D.L.clusters].sort((a, b) => b.n - a.n);
  return (
    <Popover.Root>
      <Tip label={t('Slice and hide topics')} side="left">
        <Popover.Trigger ref={(el: HTMLElement | null) => setStage(el?.closest<HTMLElement>('.bk') ?? null)} className="k-chip bk-more bk-rail-btn" aria-label={t('Slice and hide topics')} data-on={slab || hide.length ? '' : undefined}><Icon icon={SlidersHorizontal} size={18} /></Popover.Trigger>
      </Tip>
      <Popover.Portal container={stage}>
        <Popover.Positioner className="bk-more-pos" side={side} align="end" sideOffset={10} collisionAvoidance={{ side: 'none', align: 'shift' }}>
          <Popover.Popup className="bk-more-pop bk-view-pop" aria-label={t('Slice and hide topics')}>
            <p className="t-label bk-look-lab" aria-hidden="true">{t('Slice')}</p>
            <div className="bk-look">
              <Seg label={t('Slice')} value={idOf(slab)} onChange={(id) => { const a = AXES.find((x) => x.id === id)!; setSlab(a.axis === null ? null : { axis: a.axis, pos: slab?.pos ?? 0.5 }); }} items={AXES.map((a) => ({ id: a.id, label: a.word() }))} />
            </div>
            {slab && <input className="bk-slab" type="range" min={0} max={100} value={Math.round(slab.pos * 100)} aria-label={t('Slice position')} onChange={(e) => setSlab({ axis: slab.axis, pos: Number(e.target.value) / 100 })} />}
            {topics.length > 0 && <p className="t-label bk-look-lab bk-hide-lab" id="bk-hide-lab">{t('Hide topics')}</p>}
            <ul className="bk-hide" aria-labelledby="bk-hide-lab">
              {topics.map((c) => (
                <li key={c.id}>
                  <label><input type="checkbox" checked={hide.includes(c.id)} onChange={() => toggleHidden(c.id)} /><span lang={langOf(c.title)}>{c.title}</span></label>
                </li>
              ))}
            </ul>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}
