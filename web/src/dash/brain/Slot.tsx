import { useEffect, useRef } from 'react';
import { useStore } from '../../store';
import { t } from '../../i18n';
import { LIVE } from '../mode';
import { route } from '../route';
import { dash } from '../store';
import { bs, ctl, hostEl, placeBrain, slotGone } from './host';
import { kindWord } from '../search';
import { modelOf, siteWords, stateWord, stateOf } from './model';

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
  const { home } = useStore(dash);
  if (!tip || at !== where || !home) return null;
  const m = modelOf(home), p = m.pages.get(tip.id);
  const n: any = !p ? ctl()?.node(tip.id) : null;
  const w = hostEl()?.clientWidth ?? 0;
  const left = tip.x + 14 + 280 > w ? Math.max(8, tip.x - 14 - 280) : tip.x + 14;
  const lobe = p ? m.clusters.get(p.cluster ?? '') : null, st = p && p.kind === 'concept' ? stateOf(m, p.id) : null;
  return (
    <div className="brain-tip" aria-hidden="true" style={{ left, top: tip.y + 14 }}>
      <b>{p ? p.title : String(n?.title ?? tip.id)}</b>
      <span className="k">
        {p ? <><span>{kindWord(p.kind)}</span>{st && <span>{stateWord(st)}</span>}{lobe && <span>{lobe.title}</span>}</>
          : siteWords(n ?? {}).map((x, i) => <span key={i}>{x}</span>)}
      </span>
    </div>
  );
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
      <HoverTip where={where} />
    </div>
  );
}
