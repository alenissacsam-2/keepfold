import { Maximize, Maximize2, Minimize2, Minus, Plus, Sparkles } from 'lucide-react';
import { Icon } from '../../kit';
import Tip from '../../Tip';
import { t } from '../../i18n';
import { useStore } from '../../store';
import type { BrainData } from './data';
import LookMenu from './LookMenu';
import ViewMenu from './ViewMenu';
import { bk, toggleFull, toggleLens } from './store';

// The stage's control rail: a slim glass strip standing on the right edge, above the key and clear of the ask bar. Zoom in, out and fit; on the 3D stages also the full view
// and the slice menu. The full view hides the header, so there the rail also carries the lens and the Look menu. The keys (+ - 0 E R) answer as before.
type Zoom = { in: () => void; out: () => void; fit: () => void; fitWord: string };

export default function StageRail({ zoom, D }: { zoom: Zoom; D?: BrainData }) {
  const { full, lens } = useStore(bk);
  return (
    <div className="bk-rail bk-bar k-glass" role="group" aria-label={t('Stage controls')}>
      {full && (
        <>
          <Tip label={t('Memory lens (R)')} side="left"><button type="button" className="k-chip bk-rail-btn" aria-pressed={lens} aria-label={t('Memory lens')} aria-keyshortcuts="R" onClick={toggleLens}><Icon icon={Sparkles} size={18} /></button></Tip>
          <LookMenu rail side="left" />
          <hr className="bk-rail-sep" />
        </>
      )}
      <div className="bk-zoom" role="group" aria-label={t('Zoom')}>
        <button type="button" aria-label={t('Zoom in')} onClick={zoom.in}><Icon icon={Plus} size={18} /></button>
        <button type="button" aria-label={t('Zoom out')} onClick={zoom.out}><Icon icon={Minus} size={18} /></button>
        <button type="button" aria-label={zoom.fitWord} onClick={zoom.fit}><Icon icon={Maximize} size={18} /></button>
      </div>
      {D && (
        <>
          <hr className="bk-rail-sep" />
          <Tip label={t('Full view (E), Esc leaves')} side="left">
            <button type="button" className="k-chip bk-rail-btn" aria-pressed={full} aria-label={t('Full view')} aria-keyshortcuts="E" onClick={toggleFull}><Icon icon={full ? Minimize2 : Maximize2} size={18} /></button>
          </Tip>
          <ViewMenu D={D} side="left" />
        </>
      )}
    </div>
  );
}
