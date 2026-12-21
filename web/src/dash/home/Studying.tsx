import { useMemo } from 'react';
import { Ring, Tile } from '../../kit';
import { t, tn } from '../../i18n';
import { countsLine, pathsOf, whereYouAre } from '../study/paths';
import { pathHref } from '../study/PathCard';
import { show } from '../route';
import { useCtx } from './ctx';
import { closeBrackets } from './words';

const SHOWN = 3;

// Studying now: the learning paths going at once, so a learner with History, Economics and placement prep sees all three. Each row
// opens its path on the Study page (#study/<id>; the Study page itself opens from here).
export default function Studying() {
  const { home } = useCtx();
  const rows = useMemo(() => pathsOf(home), [home]);
  if (!rows.length) return null; // the student's Home shows no empty box
  return (
    <Tile as="section" className="hm-studying" aria-labelledby="studying-h">
      <div className="hm-kept-head">
        <h2 id="studying-h" className="t-label">{t('Studying now')}</h2>
        <span className="t-label hm-muted">{tn(rows.length, '{n} path', '{n} paths')}</span>
      </div>
      <ul className="hm-subj">
        {rows.slice(0, SHOWN).map((p) => {
          const c = countsLine(p), w = whereYouAre(p);
          const line = w.finished ? '' : [w.phase?.title, w.step ?? w.phase?.next].filter((x) => x && x !== p.title).join(' · '); // a one-phase plan's phase is named like the path: not said twice
          return (
            <li key={p.id}>
              <span className="hm-pct"><Ring value={c.solidPct} hot={c.solidPct > 0} size={36} /><b>{c.total ? `${c.solidPct}%` : '–'}</b></span>
              <div>
                <button type="button" className="hm-open" data-user-content onClick={() => show(pathHref(p.id).slice(1))}>{p.title}</button>
                <p className="hm-when" data-user-content>{closeBrackets(line)}</p>
              </div>
            </li>
          );
        })}
      </ul>
      {rows.length > SHOWN && <p className="hm-soft hm-more">{t('+{n} more', { n: rows.length - SHOWN })}</p>}
    </Tile>
  );
}
