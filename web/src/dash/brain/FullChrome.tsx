import { Minimize2, Search } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { t } from '../../i18n';
import { useStore } from '../../store';
import { bf, bs, setDrawer, setFull, typeFind, watchKeepOut } from './host';
import { FULL_KEY, STAGE_HINTS } from './keys';

// What the full view adds over the stage: a bar at the top (leave, the search, the filters drawer) and a strip of the
// keys at the bottom. The strip is built from keys.ts, so it says what Help says. Plain text throughout.
export default function FullChrome() {
  const { full, drawer } = useStore(bs);
  const f = useStore(bf);
  const keys = useRef<HTMLUListElement>(null);
  useEffect(() => (keys.current ? watchKeepOut(keys.current) : undefined), [full]);
  if (!full) return null;
  return (
    <>
      <div className="full-top">
        <button type="button" className="full-btn full-leave" id="full-leave" aria-label={t('Leave full view')} title={t('Leave full view ({key})', { key: FULL_KEY })} onClick={() => setFull(false)}>
          <Minimize2 size={16} strokeWidth={1.75} aria-hidden="true" /><span className="full-word">{t('Leave full view')}</span>
        </button>
        <div className="full-find">
          <Search size={16} strokeWidth={1.75} aria-hidden="true" />
          <input id="bq-full" type="search" autoComplete="off" aria-label={t('Find in the brain')} placeholder={t('Find in the brain')} value={f.text} aria-keyshortcuts="/"
            onChange={(e) => typeFind(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Escape' && f.text) { e.preventDefault(); typeFind(''); } }} />
          <kbd aria-hidden="true">/</kbd>
        </div>
        <div className="full-end">
          <span className="full-note" aria-hidden="true">{f.note}</span>
          <button type="button" className="full-btn" id="full-filters" aria-expanded={drawer} aria-controls="rail" onClick={() => setDrawer(!drawer)}>{t('Filters')}</button>
        </div>
      </div>
      <ul className="full-hints" ref={keys} aria-label={t('Keys in the full view')}>
        {STAGE_HINTS.map((h) => <li key={h.t}><kbd>{h.k}</kbd> {h.t}</li>)}
      </ul>
    </>
  );
}
