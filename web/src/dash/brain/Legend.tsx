import { ChevronDown, ChevronUp } from 'lucide-react';
import { useState } from 'react';
import { useStore } from '../../store';
import { Chip, Icon } from '../../kit';
import { langOf, t } from '../../i18n';
import type { BrainData } from './data';
import { MODE_LINES } from './model';
import { bk, pick, toggleLayer, type Layer, type View } from './store';

// The key to the stage, in a matte tile under the card, and its chips are switches: each one lights only that layer and dims the rest
// (the same layer as the "N due in all" chip in the top bar). The map has its coral dot and hollow ring; the 3D views add the websites, and say how to move.
// Beside them a folded list of the eight biggest clusters, each a button that picks it (the names are on the stage only as far as they fit).
const TOP = 8;
const CHIPS: { id: Exclude<Layer, null>; word: () => string; key: string; three?: boolean }[] = [
  { id: 'recent', word: () => t('Kept in the last hour'), key: 'bk-key-coral' },
  { id: 'due', word: () => t('Due'), key: 'bk-key-ring' },
  { id: 'sites', word: () => t('Sites'), key: 'bk-key-site', three: true },
];

export default function Legend({ D, view }: { D: BrainData; view: View }) {
  const { layer, lens, sel } = useStore(bk), three = view === 'brain' || view === 'galaxy', [open, setOpen] = useState(false);
  const top = [...D.L.clusters].sort((a, b) => b.n - a.n).slice(0, TOP);
  return (
    <div className="bk-legend k-tile" role="group" aria-label={t('Key')}>
      {CHIPS.filter((c) => !c.three || three).map((c) => (
        <Chip key={c.id} className="bk-key" selected={layer === c.id} onClick={() => toggleLayer(c.id)}><b className={c.key} aria-hidden="true" />{c.word()}</Chip>
      ))}
      {top.length > 0 && (
        <Chip className="bk-fold" aria-expanded={open} aria-controls="bk-top-clusters" onClick={() => setOpen(!open)}>{t('Top clusters')}<Icon icon={open ? ChevronUp : ChevronDown} size={14} /></Chip>
      )}
      {open && (
        <ul id="bk-top-clusters" className="bk-top-clusters">
          {top.map((c) => (
            <li key={c.id}>
              <button type="button" className="bk-link" aria-pressed={sel?.id === c.id} onClick={() => pick({ kind: 'cluster', id: c.id })}>
                <i className="bk-dot" aria-hidden="true" style={{ ['--dot' as string]: `var(--bk-c${c.slot})` }} /><span lang={langOf(c.title)}>{c.title}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <span className="bk-key-note">{three && lens ? MODE_LINES.memory : view === 'map' ? t('Bigger star: more recalled') : view === 'galaxy' ? t('A cluster is a system, its memories orbit it. Websites ring the galaxy, an arc for each kind.') : t('Drag to turn, scroll to zoom, click to pick.')}</span>
    </div>
  );
}
