import { Clock, Hourglass, Replace, type LucideIcon } from 'lucide-react';
import type { CardSpec } from '../cards';
import { Pill } from '../kit';
import { t } from '../i18n';

/* The graph vocabulary's words (recent, expiring, superseded) as kit pills on a review card, with the one-line legend that stays on
   the page while a pill does. Ink only: an icon and the word, no border (a border means "click me"). */
export type Vocab = 'recent' | 'expiring' | 'superseded';
const WORD: Record<Vocab, [string, string]> = {
  recent: [t('Recent'), t('touched in the last 7 days.')],
  expiring: [t('Expiring'), t('past its end date or due for a check within 14 days.')],
  superseded: [t('Replaced'), t('a page says something newer took its place.')],
};
const ICON: Record<Vocab, LucideIcon> = { recent: Clock, expiring: Hourglass, superseded: Replace };
export const VocabChip = ({ k }: { k: Vocab }) => <Pill className="vchip" icon={ICON[k]} data-vocab={k}>{WORD[k][0]}</Pill>;

/** The legend: every chip with what it means; a line of text, so it is always one tap away (none). */
export const VocabLegend = () => (
  <p className="rc-legend t-raw" id="vocab-legend">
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
