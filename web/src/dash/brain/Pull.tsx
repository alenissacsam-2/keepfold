import { ChevronLeft } from 'lucide-react';
import Tip from '../../Tip';
import { Icon } from '../../kit';
import { t } from '../../i18n';
import { useStore } from '../../store';
import type { BrainData } from './data';
import { bk, pick } from './store';

// The pull tab on the stage's right edge: the way to the inspector (the card) when nothing is picked. It opens the biggest cluster's card; the card's own close button, Esc or
// a click on the empty stage puts it away. Gone while a card is open: the card is the edge then.
export default function Pull({ D }: { D: BrainData }) {
  const { sel } = useStore(bk);
  const top = D.L.clusters.reduce<(typeof D.L.clusters)[number] | null>((a, c) => (!a || c.n > a.n ? c : a), null);
  if (sel || !top) return null;
  return (
    <Tip label={t('Open inspector')} side="left" delay={200}>
      <button type="button" className="bk-pull" aria-label={t('Open inspector')} onClick={() => pick({ kind: 'cluster', id: top.id })}><Icon icon={ChevronLeft} size={18} /></button>
    </Tip>
  );
}
