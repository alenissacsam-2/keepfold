import { useStore } from '../../store';
import { Chip } from '../../kit';
import { t } from '../../i18n';
import { MODE_LINES } from './model';
import { bk, toggleLayer, type Layer, type View } from './store';

// The key to the stage, in a matte tile under the card, and its chips are switches: each one lights only that layer and dims the rest
// (the same layer as the "N due" chip in the top bar). The map has its coral dot and hollow ring; the 3D views add the websites, and say how to move.
const CHIPS: { id: Exclude<Layer, null>; word: () => string; key: string; three?: boolean }[] = [
  { id: 'recent', word: () => t('Kept in the last hour'), key: 'bk-key-coral' },
  { id: 'due', word: () => t('Due'), key: 'bk-key-ring' },
  { id: 'sites', word: () => t('Sites'), key: 'bk-key-site', three: true },
];

export default function Legend({ view }: { view: View }) {
  const { layer, lens } = useStore(bk), three = view === 'brain' || view === 'galaxy';
  return (
    <div className="bk-legend k-tile" role="group" aria-label={t('Key')}>
      {CHIPS.filter((c) => !c.three || three).map((c) => (
        <Chip key={c.id} className="bk-key" selected={layer === c.id} onClick={() => toggleLayer(c.id)}><b className={c.key} aria-hidden="true" />{c.word()}</Chip>
      ))}
      <span className="bk-key-note">{three && lens ? MODE_LINES.memory : view === 'map' ? t('Bigger star: more recalled') : view === 'galaxy' ? t('A cluster is a system, its memories orbit it. Websites ring the galaxy, an arc for each kind.') : t('Drag to turn, scroll to zoom, click to pick.')}</span>
    </div>
  );
}
