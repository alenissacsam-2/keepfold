import { meta, t } from '../../i18n';
import type { BrainData } from './data';
import { agoOf, type Ago } from './rules';

// one formatter per language: making one costs about as much as a row of the List
let rtf: Intl.RelativeTimeFormat | null = null, rtfFor = '';
/** "now", "2 days ago", "1 week ago": an Ago in the page's language. */
export function agoText(a: Ago): string {
  if (a.unit === 'now') return t('now');
  if (a.unit === 'today') return t('today');
  if (a.unit === 'yesterday') return t('yesterday');
  const unit = a.unit === 'min' ? 'minute' : a.unit;
  try {
    const loc = meta().locale + '-u-nu-latn';
    if (!rtf || rtfFor !== loc) { rtf = new Intl.RelativeTimeFormat(loc, { numeric: 'auto' }); rtfFor = loc; }
    return rtf.format(-a.n, unit);
  } catch {
    return `${a.n} ${unit}`;
  }
}

/** When memory i was kept, as the card words it: the layout's own stamp when it has one, else the page's date. */
export const keptWords = (D: BrainData, i: number, now: number): string => agoText(keptAgo(D, i, now));

export const keptAgo = (D: BrainData, i: number, now: number): Ago => {
  const p = D.pages[i];
  return agoOf(D.L.kept[i], String(p?.updated || p?.date || ''), now, D.m.day);
};
