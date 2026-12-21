import { useMemo } from 'react';
import type { BrainData } from './data';
import { stateOf } from './model';
import { filterMask, keptLastHour } from './rules';
import { bk } from './store';
import { useStore } from '../../store';

/** The filter as a mask over the memories (a concept state counts too); null when nothing is filtered. One answer for the map and the 3D stage. */
export function useHits(D: BrainData): Uint8Array | null {
  const { q, state, layer } = useStore(bk);
  return useMemo(() => {
    let out = filterMask(q, D.hay);
    if (state) {
      out = out ? out.slice() : new Uint8Array(D.L.n).fill(1);
      for (let i = 0; i < D.L.n; i++) if (out[i] && (D.pages[i]?.kind !== 'concept' || stateOf(D.m, D.L.ids[i]) !== state)) out[i] = 0;
    }
    if (layer) {
      out = out ? out.slice() : new Uint8Array(D.L.n).fill(1);
      const now = Date.now();
      for (let i = 0; i < D.L.n; i++) if (out[i] && !(layer === 'due' ? D.dueAt[i] : layer === 'recent' ? keptLastHour(D.L.kept[i], now) : false)) out[i] = 0; // 'sites': no memory stays lit
    }
    return out;
  }, [q, state, layer, D]);
}
