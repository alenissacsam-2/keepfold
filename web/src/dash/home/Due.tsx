import { useMemo } from 'react';
import { Copy } from 'lucide-react';
import { Bars, Btn, Tile } from '../../kit';
import { useStore } from '../../store';
import { needs } from '../needs';
import { toast } from '../../feedback';
import { t } from '../../i18n';
import { copyText } from '../copy';
import { useCtx } from './ctx';
import { dueMinutes, dueWeek } from './glance';
import { dayLetter, dayLong } from './words';

const SHOWN = 4;

// Due today: how many, the way in (the one filled button, at the top; its minutes are the lead line's), the week as bars (today lit) and the few that are due. The dashboard only reads, so the button
// copies the command that starts the review in an AI app.
export default function Due() {
  const { home, byId } = useCtx();
  const d = useMemo(() => dueWeek(home, byId), [home, byId]);
  const lines = useStore(needs).n;
  const top = Math.max(1, ...d.days.map((x) => x.n));
  const start = async () => {
    if (await copyText('/keepfold review')) toast.ok(t('Copied /keepfold review. Paste it into Claude or another AI app to start.'));
    else toast.error(t('Could not copy. Type /keepfold review in your AI app.'));
  };
  return (
    <Tile as="section" className="hm-due" aria-labelledby="due-h">
      <h2 id="due-h" className="t-label">{t('Due today')}</h2>
      <p className="t-display hm-big" data-count={d.count}>{d.count}</p>
      {d.reviews > 0 && (
        <>
          <Btn variant="primary" size="lg" className="hm-wide hm-start" data-sound="keep" aria-describedby="due-cap" onClick={() => void start()}><Copy size={16} aria-hidden="true" />{t('Start review')}</Btn>
          <p id="due-cap" className="k-cap">{t('/keepfold review · paste in Claude ({time})', { time: t('{n} min', { n: dueMinutes(d, lines) }) })}</p>
        </>
      )}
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
    </Tile>
  );
}
