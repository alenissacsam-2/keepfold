import { useMemo } from 'react';
import { t } from '../../i18n';
import { useCtx } from './ctx';
import { weekDots } from './glance';
import { dayLetter, dayLong, kindWord } from './words';

// Kept, last 7 days: one column a day (Monday first, like the due bars; a day after today's is last week's), one dot for each thing kept, one of five mineral hues for each kind.
// Every hue has its word in the key beside the heading, so the colour is never the only cue. A column's name carries its count.
export default function Week() {
  const { home, personal, today } = useCtx();
  const w = useMemo(() => weekDots(home, personal), [home, personal]);
  if (!w) return null; // no empty box
  return (
    <section className="hm-week" aria-labelledby="week-h">
      <div className="hm-week-head">
        <h2 id="week-h" className="t-label">{t('Kept, last 7 days')}</h2>
        <ul className="hm-key">{w.legend.map((l) => <li key={l.hue}><i className="hm-pip" data-hue={l.hue} aria-hidden="true" />{l.kind ? kindWord(l.kind) : t('Other')}</li>)}</ul>
      </div>
      <ol className="hm-wk">
        {w.days.map((d) => (
          <li key={d.day} aria-current={d.day === today ? 'date' : undefined} data-earlier={d.earlier || undefined}>
            <span className="hm-wk-dots" role="img" aria-label={t('{day}: {n} kept', { day: dayLong(d.day), n: String(d.hues.length) })}>
              {d.hues.map((h, i) => <i key={i} className="hm-pip" data-hue={h} />)}
            </span>
            <span className="hm-wk-d" aria-hidden="true">{dayLetter(d.day)}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}
