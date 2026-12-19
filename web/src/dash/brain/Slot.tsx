import { useEffect, useRef } from 'react';
import { useStore } from '../../store';
import { t } from '../../i18n';
import { LIVE } from '../mode';
import { route } from '../route';
import { dash } from '../store';
import { bs, hostEl, placeBrain, slotGone } from './host';
import HoverCard from './HoverCard';
import StageTitle from './StageTitle';

/* eslint-disable @typescript-eslint/no-explicit-any */
// A place for the brain: Home's board or the Brain tab's stage. The element React makes is empty;
// `placeBrain` appends the one engine host to it (React never renders inside the host).
export function NoBrain() {
  return (
    <p className="brain-none">
      {t('The 3D brain could not start on this computer.')}
      {LIVE && <> <button type="button" className="linkbtn" onClick={() => location.reload()}>{t('Reload')}</button></>}
    </p>
  );
}

function HoverTip({ where }: { where: 'home' | 'brain' }) {
  const { tip, where: at } = useStore(bs);
  if (!tip || at !== where) return null;
  return <HoverCard id={tip.id} x={tip.x} y={tip.y} follow={hostEl()} />;
}

export default function BrainSlot({ where }: { where: 'home' | 'brain' }) {
  const ref = useRef<HTMLDivElement>(null);
  const cur = useStore(route).current;
  const { view, failed } = useStore(bs);
  const { home } = useStore(dash);
  const active = !!home && (where === 'home' ? cur === 'home' : cur === 'brain' && view === '3d');
  const first = useRef(true);
  useEffect(() => {
    const el = ref.current;
    return () => { if (el) slotGone(where, el); };
  }, [where]);
  useEffect(() => {
    const el = ref.current;
    if (!active || !el) return;
    // the first mount waits for the first paint: the layout is the slow part
    if (first.current && !hostEl()) {
      first.current = false;
      const t = setTimeout(() => placeBrain(el, where), 50);
      return () => clearTimeout(t);
    }
    first.current = false;
    placeBrain(el, where);
  }, [active, where, home?.brain]);
  return (
    <div className="brain-stage" data-stage={where}>
      <div className={where === 'home' ? 'brain-slot' : 'brain-slot brain-slot-tab'} data-slot={where} ref={ref}>
        {failed && where === 'home' && <NoBrain />}
      </div>
      {where === 'brain' && <StageTitle />}
      <HoverTip where={where} />
    </div>
  );
}
