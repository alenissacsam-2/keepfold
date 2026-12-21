import { useMemo } from 'react';
import { Ring, Tile } from '../../kit';
import { t, tn } from '../../i18n';
import { subjectsOf } from '../study/model';
import { stepLine, whenLine } from '../study/Subjects';
import { show } from '../route';
import { useCtx } from './ctx';
import { closeBrackets } from './words';

const SHOWN = 4;

// Studying now: the plans going at once, so a learner with History, Economics and placement prep sees all three. Opens the Study page.
export default function Studying() {
  const { home, today } = useCtx();
  const rows = useMemo(() => subjectsOf(home), [home]);
  if (!rows.length) return null; // the student's Home shows no empty box
  return (
    <Tile as="section" className="hm-studying" aria-labelledby="studying-h">
      <div className="hm-kept-head">
        <h2 id="studying-h" className="t-label">{t('Studying now')}</h2>
        <span className="t-label hm-muted">{tn(rows.length, '{n} subject', '{n} subjects')}</span>
      </div>
      <ul className="hm-subj">
        {rows.slice(0, SHOWN).map((s) => (
          <li key={s.id}>
            <span className="hm-pct"><Ring value={s.pct ?? 0} hot={s.pct != null && s.pct > 0} size={36} /><b>{s.pct != null ? `${s.pct}%` : '–'}</b></span>
            <div>
              <button type="button" className="hm-open" data-user-content onClick={() => show('study')}>{s.title}</button>
              <p className="hm-when" data-user-content>{[closeBrackets(stepLine(s)), whenLine(s, today)].filter(Boolean).join(' · ')}</p>
            </div>
          </li>
        ))}
      </ul>
      {rows.length > SHOWN && <p className="hm-soft hm-more">{t('+{n} more', { n: rows.length - SHOWN })}</p>}
    </Tile>
  );
}
