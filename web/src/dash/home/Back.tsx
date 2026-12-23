import { t, tn } from '../../i18n';
import { readerBus } from '../reader/bus';
import { MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { fmtMonth, isDay } from './model';
import { shownTitle } from '../../titleText';

/* eslint-disable @typescript-eslint/no-explicit-any */
const SHOWN = 2, WEEK_MS = 7 * 864e5;

// Back on your mind: what the vault brings back (home.resurface), each with why when it is known (the notes of this week that link to it), else the month it is from.
export default function Back() {
  const { home, byId, today } = useCtx();
  const arrive = useArrive();
  const rows = ((home.resurface || []) as any[]).slice(0, SHOWN);
  if (!rows.length) return null; // no empty box
  const now = Date.parse(today + 'T00:00:00Z');
  const linked = (id: string) => home.pages.filter((p) => { const at = Date.parse(String(p.date || p.updated || '').slice(0, 10) + 'T00:00:00Z'); return p.links?.includes(id) && now - at < WEEK_MS && at - now < 2 * 864e5; }).length;
  const when = (id: string) => {
    const n = linked(id);
    if (n) return tn(n, 'Linked from {n} note this week', 'Linked from {n} notes this week');
    const p = byId.get(id), d = p && (p.date || p.updated);
    return isDay(d) ? t('From {month}', { month: fmtMonth(d) }) : '';
  };
  return (
    <MTile as="section" className="hm-back" aria-labelledby="back-h" {...arrive}>
      <h2 id="back-h" className="t-label">{t('Back on your mind')}</h2>
      <ul className="hm-ideas">
        {rows.map((r) => (
          <li key={r.id}>
            <button type="button" className="hm-open" data-user-content onClick={(e) => readerBus.open(r.id, e.currentTarget)}>{byId.get(r.id)?.title ?? shownTitle(r.title)}</button>
            <p className="hm-when" data-user-content>{when(r.id) || r.summary || ''}</p>
          </li>
        ))}
      </ul>
    </MTile>
  );
}
