import { useMemo } from 'react';
import { Copy } from 'lucide-react';
import { Bars, Btn } from '../../kit';
import { useStore } from '../../store';
import { needs } from '../needs';
import { toast } from '../../feedback';
import { t } from '../../i18n';
import { copyText } from '../copy';
import { show } from '../route';
import { MLi, MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { dueMinutes, dueWeek } from './glance';
import Roll from './Roll';
import { dayLetter, dayLong } from './words';

const SHOWN = 4;

// Due today: how many, the way in (the one filled button, at the top; its minutes are the lead line's), the week as bars (today lit) and the few that are due. The dashboard only reads, so the button
// copies the command that starts the review in an AI app. The rows carry no colour dot: a dot with no word beside it said nothing a learner could read.
export default function Due() {
  const { home, byId, studies } = useCtx();
  const arrive = useArrive(), row = useArrive(true);
  const d = useMemo(() => dueWeek(home, byId), [home, byId]);
  const lines = useStore(needs).n;
  const top = Math.max(1, ...d.days.map((x) => x.n));
  const start = async () => {
    if (await copyText('/keepfold review')) toast.ok(t('Copied /keepfold review. Paste it into Claude or another AI app to start.'));
    else toast.error(t('Could not copy. Type /keepfold review in your AI app.'));
  };
  return (
    <MTile as="section" className="hm-due" aria-labelledby="due-h" {...arrive}>
      <h2 id="due-h" className="t-label">{t('Due today')}</h2>
      <p className="t-display hm-big" data-count={d.count}><Roll value={d.count} /></p>
      {d.reviews > 0 && (
        <>
          <Btn variant="primary" size="lg" className="hm-wide hm-start" data-sound="keep" aria-describedby="due-cap" onClick={() => void start()}><Copy size={16} aria-hidden="true" />{t('Start review')}</Btn>
          <p id="due-cap" className="k-cap">{t('/keepfold review · paste in Claude ({time})', { time: t('{n} min', { n: dueMinutes(d, lines) }) })}</p>
        </>
      )}
      <Bars values={d.days.map((x) => (x.n ? 24 + (76 * x.n) / top : 0))} lit={d.todayAt} labels={d.days.map((x) => dayLetter(x.day))} counts={d.days.map((x) => x.n)}
        label={t('Due each day this week: {days}', { days: d.days.map((x) => `${dayLong(x.day)} ${x.n}`).join(', ') })} />
      {d.rows.length === 0 ? <p className="hm-soft">{t('Nothing is due today.')}</p> : (
        <ul className="hm-due-rows">
          {d.rows.slice(0, SHOWN).map((r, i) => <MLi key={r.id + i} {...row}><span data-user-content>{r.title}</span></MLi>)}
          {d.rows.length > SHOWN && (
            <li className="hm-all"><Btn variant="ghost" sm onClick={() => show(studies ? 'study' : 'brain')}>{t('See all {n}', { n: d.rows.length })}</Btn></li>
          )}
        </ul>
      )}
    </MTile>
  );
}
