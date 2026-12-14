import type { ReactNode } from 'react';
import type { CardSpec } from '../cards';
import { t } from '../i18n';
import './r3a.css';

/* R3a: what Needs you and Today's wrap-up add to the R3d card. The graph vocabulary's border words (parity #3: recent, expiring,
   superseded) as chips on a review card, with the one-line legend that is always on the page while a chip is. Ink only: the border's
   style carries the word (solid, dotted, dashed), never colour. */
export type Vocab = 'recent' | 'expiring' | 'superseded';
const WORD: Record<Vocab, [string, string]> = {
  recent: [t('Recent'), t('touched in the last 7 days.')],
  expiring: [t('Expiring'), t('past its end date or due for a check within 14 days.')],
  superseded: [t('Replaced'), t('a page says something newer took its place.')],
};
export const VocabChip = ({ k }: { k: Vocab }) => <span className="vchip" data-vocab={k}>{WORD[k][0]}</span>;

/** The legend: every chip with what it means; a line of text, so it is always one tap away (none). */
export const VocabLegend = () => (
  <p className="r3a-legend" id="vocab-legend">
    {(Object.keys(WORD) as Vocab[]).map((k) => <span key={k}><VocabChip k={k} /> {WORD[k][1]}</span>)}
  </p>
);

const DAY = 86400000;
/** A review card's chip, from what its data says: a line suggested in the last 7 days is recent; an end date passed, or a check due, is expiring. */
export function vocabOf(c: CardSpec, now = Date.now()): Vocab | null {
  const kind = c.id.split(':')[0];
  if (kind === 'expired' || kind === 'goal' || kind === 'stale') return 'expiring';
  const m = c.since ? /^\d{4}-\d{2}-\d{2}/.exec(c.since) : null;
  if (kind === 'pending' && m && now - Date.parse(m[0]) <= 7 * DAY && now >= Date.parse(m[0])) return 'recent';
  return null;
}

/** The card with its chip after its sub line. */
export function chipped(c: CardSpec): CardSpec {
  const k = vocabOf(c);
  return k ? { ...c, sub: <>{c.sub}{c.sub ? ' ' : ''}<span className="vline"><VocabChip k={k} /></span></> } : c;
}

/** A lead line: a number in ink, then the sentence. */
export const Lead = ({ children }: { children: ReactNode }) => <p className="r3a-lead">{children}</p>;
