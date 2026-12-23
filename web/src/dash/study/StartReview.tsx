import { useId, useState } from 'react';
import { Btn } from '../../kit';
import { t, tn } from '../../i18n';
import { copyText } from '../copy';
import { minutesFor } from '../home/glance';
import { LIVE } from '../mode';
import { ReviewDialog, useReviewQueue } from './Review';

/** The Study page's one "Start review", the same job as Home's. With cards due (live only) it opens the review here and says how many and how long;
 *  with none, or in a snapshot, it copies the command and says so. Its caption names the button (aria-describedby). */
export default function StartReview({ size, className }: { size?: 'lg'; className?: string }) {
  const { queue, load } = useReviewQueue(), [open, setOpen] = useState(false);
  const cap = useId(), id = useId();
  const cards = LIVE ? queue.cards.length : 0;
  return (
    <>
      <Btn id={id} variant="primary" size={size} className={className} aria-describedby={cap} data-sound="keep" onClick={() => (cards > 0 ? setOpen(true) : void copyText('/keepfold review'))}>{t('Start review')}</Btn>
      <p id={cap} className="k-cap">{cards > 0 ? tn(cards, '{n} card, about {min} min', '{n} cards, about {min} min', { min: minutesFor(cards, 0) }) : t('Copies /keepfold review')}</p>
      {LIVE && <ReviewDialog open={open} cards={queue.cards} onClose={() => { setOpen(false); void load(); }} finalFocus={() => document.getElementById(id)} />}
    </>
  );
}
