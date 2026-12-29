import { useMemo } from 'react';
import { Btn } from '../../kit';
import { t } from '../../i18n';
import { readerBus } from '../reader/bus';
import { MTile, useArrive } from './arrive';
import { pageTitle } from './chatTitle';
import { useCtx } from './ctx';
import { keptItems, lastChat } from './glance';
import { kindWord, since } from './words';

// Pick up (the memory edition): the chat you worked in last, and one button to open it again. No chat, no tile; and never a page another tile already shows (Back on your mind, the first row of Just kept). The button is secondary:
// the page's one ember belongs to what is due, and in this edition to the dock.
export default function Pickup() {
  const { home, byId } = useCtx();
  const arrive = useArrive();
  const p = useMemo(() => {
    const shown = new Set<string>([...((home.resurface || []) as { id: string }[]).slice(0, 2).map((r) => r.id), ...keptItems(home, byId, 1).map((k) => k.id)]);
    return lastChat(home, shown);
  }, [home, byId]);
  if (!p) return null;
  const when = since(String(p.updated || p.date || ''));
  return (
    <MTile as="section" className="hm-pickup" aria-labelledby="pick-h" {...arrive}>
      <div>
        <h2 id="pick-h" className="t-label">{t('Pick up')}</h2>
        <p id="pick-t" className="t-title hm-pick-t" data-user-content>{pageTitle(p.title, p.body, p.said)}</p>
        <p className="hm-when">{[kindWord(p.kind), when].filter(Boolean).join(', ')}</p>
      </div>
      <Btn variant="secondary" aria-describedby="pick-t" onClick={(e) => readerBus.open(p.id, e.currentTarget)}>{t('Continue')}</Btn>
    </MTile>
  );
}
