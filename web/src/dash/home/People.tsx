import { useMemo } from 'react';
import { t, tn } from '../../i18n';
import { readerBus } from '../reader/bus';
import { MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { peopleOf } from './glance';
import { initials } from './words';

const FACES = 4;

// People: the people the vault keeps a page about, the newest first. A person's page stays private unless it says private: false, so
// what shows here is what the dashboard may show.
export default function People() {
  const { home, studies } = useCtx();
  const arrive = useArrive();
  const people = useMemo(() => peopleOf(home), [home]);
  const top = people[0];
  if (studies && !top) return null; // the student's Home shows no empty box
  return (
    <MTile as="section" className="hm-people" aria-labelledby="people-h" {...arrive}>
      <h2 id="people-h" className="t-label">{t('People')}</h2>
      {top ? (
        <>
          <div className="hm-faces" aria-hidden="true">{people.slice(0, FACES).map((p, i) => <span key={p.id} className="hm-face" data-hue={i}>{initials(p.title)}</span>)}</div>
          <button type="button" className="hm-open t-title" data-user-content onClick={(e) => readerBus.open(top.id, e.currentTarget)}>{top.title}</button>
          <p className="hm-when" data-user-content>{top.summary || tn(people.length, '{n} person in your brain', '{n} people in your brain')}</p>
        </>
      ) : <p className="hm-soft">{t('The people you keep notes about show up here.')}</p>}
    </MTile>
  );
}
