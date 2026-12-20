import { useMemo } from 'react';
import { Bars, Btn, Tile } from '../../kit';
import { toast } from '../../feedback';
import { t, tn } from '../../i18n';
import { copyText } from '../copy';
import { useCtx } from './ctx';
import { dueWeek, minutesFor } from './glance';
import { dayLetter, dayLong } from './words';

const SHOWN = 4;

// Due today: how many, the week as bars (today lit), the few that are due, and the way in. The dashboard only reads, so the button
// copies the command that starts the review in an AI app.
export default function Due() {
  const { home, byId } = useCtx();
  const d = useMemo(() => dueWeek(home, byId), [home, byId]);
  const top = Math.max(1, ...d.days.map((x) => x.n));
  const start = async () => {
    if (await copyText('/keepfold review')) toast.ok(t('Copied /keepfold review. Paste it into your AI app to start.'));
    else toast.error(t('Could not copy. Type /keepfold review in your AI app.'));
  };
  return (
    <Tile as="section" className="hm-due" aria-labelledby="due-h">
      <h2 id="due-h" className="t-label">{t('Due today')}</h2>
      <p className="t-display hm-big" data-count={d.count}>{d.count}</p>
      <Bars values={d.days.map((x) => (x.n ? 24 + (76 * x.n) / top : 0))} lit={d.todayAt} labels={d.days.map((x) => dayLetter(x.day))}
        label={t('Due each day this week: {days}', { days: d.days.map((x) => `${dayLong(x.day)} ${x.n}`).join(', ') })} />
      {d.rows.length === 0 ? <p className="hm-soft">{t('Nothing is due today.')}</p> : (
        <ul className="hm-due-rows">
          {d.rows.slice(0, SHOWN).map((r, i) => (
            <li key={r.id + i}><i className="hm-dot" style={r.color ? { background: r.color } : undefined} aria-hidden="true" /><span data-user-content>{r.title}</span></li>
          ))}
          {d.rows.length > SHOWN && <li className="hm-soft">{t('{n} more', { n: d.rows.length - SHOWN })}</li>}
        </ul>
      )}
      {d.reviews > 0 && <p className="hm-soft hm-min">{t('About {min} in all.', { min: tn(minutesFor(d.reviews, 0), '{n} minute', '{n} minutes') })}</p>}
      {d.reviews > 0 && (
        <div className="hm-foot">
          <Btn variant="primary" className="hm-wide" data-sound="keep" onClick={() => void start()}>{t('Start review')} <span className="k-t">{t('{n} min', { n: minutesFor(d.reviews, 0) })}</span></Btn>
        </div>
      )}
    </Tile>
  );
}
