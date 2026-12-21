import { useMemo } from 'react';
import { t } from '../../i18n';
import { useCtx } from './ctx';
import { weekDots } from './glance';
import { dayLetter, dayLong, kindWord } from './words';

// This week: one column a day, one dot for each thing kept, one of five mineral hues for each kind. Every hue has its word in the key
// under the dots, so the colour is never the only cue. A column's name carries its count.
export default function Week() {
  const { home, personal, today, studies } = useCtx();
  const w = useMemo(() => weekDots(home, personal), [home, personal]);
  if (studies && !w) return null; // the student's Home shows no empty box
  return (
    <section className="hm-week" aria-labelledby="week-h">
      <h2 id="week-h" className="t-label">{t('This week')}</h2>
      {!w ? <p className="hm-soft">{t('Nothing kept this week yet.')}</p> : (
        <>
          <ol className="hm-wk">
            {w.days.map((d) => (
              <li key={d.day} aria-current={d.day === today ? 'date' : undefined}>
                <span className="hm-wk-dots" role="img" aria-label={t('{day}: {n} kept', { day: dayLong(d.day), n: String(d.hues.length) })}>
                  {d.hues.map((h, i) => <i key={i} className="hm-pip" data-hue={h} />)}
                </span>
                <span className="hm-wk-d" aria-hidden="true">{dayLetter(d.day)}</span>
              </li>
            ))}
          </ol>
          <ul className="hm-key">{w.legend.map((l) => <li key={l.hue}><i className="hm-pip" data-hue={l.hue} aria-hidden="true" />{l.kind ? kindWord(l.kind) : t('Other')}</li>)}</ul>
        </>
      )}
    </section>
  );
}
