import { useId, useState } from 'react';
import { Btn } from '../../kit';
import { t, tn } from '../../i18n';
import { toast } from '../../feedback';
import { useStore } from '../../store';
import { copyText } from '../copy';
import { minutesFor } from '../home/glance';
import { LIVE } from '../mode';
import { dash } from '../store';
import { ReviewDialog, useReviewQueue } from './Review';

/** Put the command on the clipboard and say where it goes. With no AI app connected there is nowhere to paste it yet: the toast offers the Connect step. */
async function copyReview(connected: boolean) {
  if (!(await copyText('/keepfold review', false))) return; // copyText says what failed
  if (connected) toast.ok(t('Copied. Paste it into Claude or another connected AI app.'));
  else toast(t('Copied. No AI app is connected yet, so connect one to paste it into.'), { kind: 'ok', long: true, action: [t('Connect'), () => { location.hash = '#connect'; }] });
}

/** The Study page's one "Start review", the same job as Home's. With cards due (live only) it opens the review here and says how many and how long;
 *  with none, or in a snapshot, it copies the command and says so. Its caption names the button (aria-describedby). */
export default function StartReview({ size, className }: { size?: 'lg'; className?: string }) {
  const { queue, load } = useReviewQueue(), [open, setOpen] = useState(false), connected = useStore(dash).home?.connected === true;
  const cap = useId(), id = useId();
  const cards = LIVE ? queue.cards.length : 0;
  return (
    <>
      <Btn id={id} variant="primary" size={size} className={className} aria-describedby={cap} data-sound="keep" onClick={() => (cards > 0 ? setOpen(true) : void copyReview(connected))}>{t('Start review')}</Btn>
      <p id={cap} className="k-cap">{cards > 0 ? tn(cards, '{n} card, about {min} min', '{n} cards, about {min} min', { min: minutesFor(cards, 0) }) : t('Copies /keepfold review')}</p>
      {LIVE && <ReviewDialog open={open} cards={queue.cards} onClose={() => { setOpen(false); void load(); }} finalFocus={() => document.getElementById(id)} />}
    </>
  );
}
