import { useEffect, useRef, useState } from 'react';
import { Btn, Tile } from '../../kit';
import { t } from '../../i18n';
import { ApiError, dapi } from '../api';
import { LIVE } from '../mode';
import { pollNow } from '../store';

// One answer an AI app marked right with nothing but its own word behind it. The server (GET /api/study/spotcheck) offers a few a day, each with the
// question, what was answered and the saved key if there was one, all plain text. A click on Yes or No is the owner's own check (POST /api/study/spotcheck
// sends the card and the click, nothing else): Yes makes it a checked pass, No takes the pass back. Live only: a snapshot has no app to write the check.
type Spot = { id: string; title: string; question: string; answer: string; key: string };

export default function SpotCheck() {
  const [cards, setCards] = useState<Spot[]>([]), [failed, setFailed] = useState(false), busy = useRef(false);
  useEffect(() => {
    if (LIVE) void dapi<{ cards: Spot[] }>('/api/study/spotcheck').then((r) => setCards(r.cards ?? []), () => {});
  }, []);
  const card = cards[0];
  if (!LIVE || !card) return null;
  const answer = async (right: boolean) => {
    if (busy.current) return;
    busy.current = true;
    try {
      await dapi('/api/study/spotcheck', { id: card.id, right });
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) { // 404: it is no longer offered (checked elsewhere): move on
        setFailed(true);
        busy.current = false;
        return;
      }
    }
    busy.current = false;
    setFailed(false);
    setCards((all) => all.slice(1));
    void pollNow(); // the concept's level may have moved
  };
  return (
    <Tile as="section" className="st4-tile st4-spot" aria-labelledby="st4-spot-h">
      <h2 id="st4-spot-h" className="t-label">{t('Check an answer')}</h2>
      <p className="t-soft st4-spot-c" data-user-content>{card.title}</p>
      <p className="st4-spot-q" data-user-content>{card.question}</p>
      <dl className="st4-spot-l">
        {card.answer && <><dt>{t('Your answer')}</dt><dd data-user-content>{card.answer}</dd></>}
        {card.key && <><dt>{t('Saved key')}</dt><dd data-user-content>{card.key}</dd></>}
      </dl>
      <p>{t('An AI app marked this right. Was this really right?')}</p>
      <div className="st4-spot-btns">
        <Btn variant="primary" onClick={() => void answer(true)}>{t('Yes')}</Btn>
        <Btn variant="secondary" onClick={() => void answer(false)}>{t('No')}</Btn>
      </div>
      {failed && <p className="st4-rv-err" role="alert">{t('That did not save. Try again.')}</p>}
    </Tile>
  );
}
