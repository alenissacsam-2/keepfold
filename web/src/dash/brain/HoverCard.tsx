import { langOf, t, tn } from '../../i18n';
import { kindWord } from '../search';
import type { BrainData } from './data';

// A compact tag beside the pointer: a memory's title and one line. It is text (a title with markup shows as written)
// and hidden from assistive tech: the keyboard has the cluster buttons and the List.
export default function HoverCard({ D, i, x, y, w }: { D: BrainData; i: number; x: number; y: number; w: number }) {
  const p = D.pages[i];
  if (!p) return null;
  const c = D.L.cl[i] >= 0 ? D.L.clusters[D.L.cl[i]].title : t('Unsorted');
  return (
    <div className="bk-tip" aria-hidden="true" style={{ left: Math.max(8, Math.min(x + 14, w - 270)), top: y + 14 }}>
      <b lang={langOf(String(p.title))}>{p.title}</b>
      <span>{`${kindWord(p.kind)}, ${c}, ${tn(D.m.deg.get(p.id) || 0, '{n} link', '{n} links')}`}</span>
    </div>
  );
}
