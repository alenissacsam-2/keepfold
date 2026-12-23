import { useMemo } from 'react';
import { Ring } from '../../kit';
import { t, tn } from '../../i18n';
import { countsLine, pathsOf, whereYouAre } from '../study/paths';
import { pathHref } from '../study/PathCard';
import { show } from '../route';
import { MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { closeBrackets } from './words';

const SHOWN = 3;

// Studying now: the learning paths going at once, so a learner with History, Economics and placement prep sees all three. Each row
// opens its path on the Study page (#study/<id>; the Study page itself opens from here).
export default function Studying() {
  const { home } = useCtx();
  const arrive = useArrive();
  const rows = useMemo(() => pathsOf(home), [home]);
  if (!rows.length) return null; // the student's Home shows no empty box
  return (
    <MTile as="section" className="hm-studying" data-few={rows.length <= 2 || undefined} aria-labelledby="studying-h" {...arrive}>
      <div className="hm-kept-head">
        <h2 id="studying-h" className="t-label">{t('Studying now')}</h2>
        <span className="t-label hm-muted">{tn(rows.length, '{n} path', '{n} paths')}</span>
      </div>
      <ul className="hm-subj">
        {rows.slice(0, SHOWN).map((p) => {
          const c = countsLine(p), w = whereYouAre(p);
          const started = c.solidPct > 0;
          // a one-phase plan's phase is named like the path: not said twice; a path with no progress says so in words (and what comes first) beside an empty dotted ring
          const next = w.step ?? w.phase?.next;
          const line = w.finished ? '' : started ? [w.phase?.title, next].filter((x) => x && x !== p.title).join(', ') : next && next !== p.title ? t('Not started. Next: {step}.', { step: next }) : t('Not started.');
          return (
            <li key={p.id}>
              {/* the slot is always there, so every title starts on one edge: a ring for a started path, an empty dotted one for the rest */}
              <span className="hm-pct" data-off={started ? undefined : ''} aria-hidden={started ? undefined : true}>{started && <><Ring value={c.solidPct} hot size={36} /><b>{`${c.solidPct}%`}</b></>}</span>
              <div>
                <button type="button" className="hm-open" data-user-content onClick={() => show(pathHref(p.id).slice(1))}>{p.title}</button>
                <p className="hm-when" data-user-content>{closeBrackets(line)}</p>
              </div>
            </li>
          );
        })}
      </ul>
      {rows.length > SHOWN && <p className="hm-soft hm-more">{t('+{n} more', { n: rows.length - SHOWN })}</p>}
    </MTile>
  );
}
