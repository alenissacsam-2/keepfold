/* The language picker (Setup, Search model step): which languages the person writes in picks the search model. English alone
   keeps Fast; an Indian language takes Best for meaning when the memory allows it. Ticking saves the choice (POST /api/setup/languages)
   and shows the answer; nothing downloads until the button is pressed, and the button starts the card's own download job. */
import { useState } from 'react';
import { Chip, State } from '../kit';
import { StartButton } from '../StartButton';
import { job, post } from '../actions';
import { t } from '../i18n';

type Lang = { code: string; name: string; measured: boolean };
export type Card = { offered: Lang[]; chosen: string[]; pick: { preset: string; why: string; mb: number; warn: boolean; unmeasured: string[] } };
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type E = any;

export function Languages({ e }: { e: E }) {
  const [card, setCard] = useState<Card>(e.languages);
  const [busy, setBusy] = useState(false);
  const { chosen, pick } = card;
  const preset = e.presets.find((p: E) => p.id === pick.preset);
  const toggle = async (code: string) => {
    setBusy(true);
    const next = chosen.includes(code) ? chosen.filter((c) => c !== code) : [...chosen, code];
    const r = await post<Card>('/api/setup/languages', { languages: next });
    if (r) setCard(r);
    setBusy(false);
  };
  const why = pick.why === 'low_ram'
    ? t('This computer has {gb} GB of memory, too little for Best for meaning. Fast reads these notes by their words only.', { gb: e.ram_gb })
    : pick.why === 'covers' ? t('Best for meaning reads your languages.') : t('Fast reads English.');
  return (
    <div className="pad lang-pick" role="group" aria-labelledby="lang-pick-h">
      <p id="lang-pick-h"><strong>{t('Which languages do you write in?')}</strong></p>
      <p className="soft">{t('Tick every one you use. Keepfold picks the search model that fits, and downloads nothing until you press the button.')}</p>
      <div className="lang-chips">
        {card.offered.map((l) => <Chip key={l.code} selected={chosen.includes(l.code)} disabled={busy} onClick={() => toggle(l.code)}>{l.name}</Chip>)}
      </div>
      {chosen.length > 0 && preset && (
        <div className="status" role="status">
          <p>{why}</p>
          {pick.unmeasured.length > 0 && <p className="soft">{t('Not measured yet: {names}. Search may find less there.', { names: pick.unmeasured.join(', ') })}</p>}
          {pick.warn && <p>{t('This is a large download. Use home Wi-Fi, not a hostel network or a phone hotspot.')}</p>}
          {e.in_use === preset.id
            ? <State s="ok" word={t('In use')} />
            : <StartButton disabled={e.busy} onClick={() => job('/api/setup/embed', { preset: preset.id })}>{t('Download {name} ({size})', { name: preset.name, size: preset.size })}</StartButton>}
        </div>
      )}
    </div>
  );
}
