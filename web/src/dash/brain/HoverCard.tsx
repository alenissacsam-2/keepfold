import { langOf, t, tn } from '../../i18n';
import { kindWord } from '../search';
import type { BrainData } from './data';
import { siteWords } from './model';

// A compact tag beside the pointer: a memory's title and one line. It is text (a title with markup shows as written)
// and hidden from assistive tech: the keyboard has the cluster buttons and the List.
const place = (x: number, y: number, w: number) => ({ left: Math.max(8, Math.min(x + 14, w - 270)), top: y + 14 });

export default function HoverCard({ D, i, x, y, w }: { D: BrainData; i: number; x: number; y: number; w: number }) {
  const p = D.pages[i];
  if (!p) return null;
  const c = D.L.cl[i] >= 0 ? D.L.clusters[D.L.cl[i]].title : t('Unsorted');
  return (
    <div className="bk-tip" aria-hidden="true" style={place(x, y, w)}>
      <b lang={langOf(String(p.title))}>{p.title}</b>
      <span>{`${kindWord(p.kind)}, ${c}, ${tn(D.m.deg.get(p.id) || 0, '{n} link', '{n} links')}`}</span>
    </div>
  );
}

/** The same tag for a website of the brain stem: its name, its category and its visits. */
export function SiteTip({ n, x, y, w }: { n: { title?: string }; x: number; y: number; w: number }) {
  return (
    <div className="bk-tip" aria-hidden="true" style={place(x, y, w)}>
      <b lang={langOf(String(n.title))}>{String(n.title)}</b>
      <span>{siteWords(n as never).join(', ')}</span>
    </div>
  );
}
