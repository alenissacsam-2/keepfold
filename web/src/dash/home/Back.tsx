import { t } from '../../i18n';
import { readerBus } from '../reader/bus';
import { MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { fmtMonth, isDay } from './model';
import { shownTitle } from '../../titleText';

/* eslint-disable @typescript-eslint/no-explicit-any */
const SHOWN = 2;

// Ideas you came back to: what the vault brings back to mind (home.resurface), each with the month it is from.
export default function Back() {
  const { home, byId, studies } = useCtx();
  const arrive = useArrive();
  const rows = ((home.resurface || []) as any[]).slice(0, SHOWN);
  if (studies && !rows.length) return null; // the student's Home shows no empty box
  const when = (id: string) => { const p = byId.get(id), d = p && (p.date || p.updated); return isDay(d) ? t('From {month}', { month: fmtMonth(d) }) : ''; };
  return (
    <MTile as="section" className="hm-back" aria-labelledby="back-h" {...arrive}>
      <h2 id="back-h" className="t-label">{t('Ideas you came back to')}</h2>
      {rows.length === 0 && <p className="hm-soft">{t('Ideas that return to your mind show up here.')}</p>}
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
