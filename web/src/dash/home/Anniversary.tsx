import { useMemo } from 'react';
import { Btn } from '../../kit';
import { t, tn } from '../../i18n';
import { readerBus } from '../reader/bus';
import { useCtx } from './ctx';
import { onThisDay } from './glance';

// On this day: the newest earlier year with pages dated today's month and day, and a way to look back at it.
export default function Anniversary() {
  const { home } = useCtx();
  const a = useMemo(() => onThisDay(home), [home]);
  if (!a) return null; // no empty box
  return (
    <section className="hm-otd" aria-labelledby="otd-h">
      <h2 id="otd-h" className="t-label">{a.years === 1 ? t('On this day, a year ago') : t('On this day, {n} years ago', { n: a.years })}</h2>
      <p className="t-title hm-otd-t" data-user-content>{a.page.title}</p>
      <p className="hm-when">{tn(a.pages, '{n} page that day', '{n} pages that day')}</p>
      <Btn variant="secondary" sm className="hm-look" onClick={(e) => readerBus.open(a.page.id, e.currentTarget)}>{t('Look back')}</Btn>
    </section>
  );
}
