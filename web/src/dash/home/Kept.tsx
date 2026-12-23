import { useMemo } from 'react';
import { Btn, Icon } from '../../kit';
import { t } from '../../i18n';
import { readerBus } from '../reader/bus';
import { show } from '../route';
import { MDiv, MLi, MTile, useArrive, useFresh } from './arrive';
import { useCtx } from './ctx';
import { keptItems, type Kept } from './glance';
import { fmtDay } from './model';
import { kindOf, kindWord, since } from './words';
import { splitWeekTitle } from './weekTitle';

// What and when: a page's source, else its kind's own hue as a dot followed by the kind in words (a hue never stands alone: the word is drawn), then the time.
function When({ k }: { k: Kept }) {
  const ago = since(k.ts);
  if (k.source) return <p className="hm-when">{[k.source, ago].filter(Boolean).join(', ')}</p>;
  return <p className="hm-when"><i className="hm-kmark" data-hue={kindOf(k.kind).hue} aria-hidden="true" />{[kindWord(k.kind), ago].filter(Boolean).join(', ')}</p>;
}

// A weekly digest's long title ("Week 51 of 2026 (14 Dec to 20 Dec 2026)") reads "This week" (or "Week 51") with its dates as a muted line under it.
function Open({ k, today }: { k: Kept; today: string }) {
  const w = splitWeekTitle(k.title, today);
  const title = w ? (w.current ? t('This week') : t('Week {n}', { n: w.n })) : k.title;
  return (
    <>
      <button type="button" className="hm-open" data-user-content={w ? undefined : ''} onClick={(e) => readerBus.open(k.id, e.currentTarget)}>{title}</button>
      {w && <p className="hm-when hm-dates">{t('{from} to {to}', { from: fmtDay(w.start), to: `${fmtDay(w.end)} ${w.end.slice(0, 4)}` })}</p>}
    </>
  );
}

// Just kept: the newest pages. The student's Home has the newest one large and the rest under it; the memory edition lists four with what each is.
// A page that is new arrives at the top and the others slide down (arrive.tsx).
export default function JustKept({ list }: { list?: boolean }) {
  const { home, byId, studies, today } = useCtx();
  const arrive = useArrive(), row = useArrive(true);
  const items = useMemo(() => keptItems(home, byId, 4), [home, byId]);
  const fresh = useFresh(items.map((k) => k.id)); // the page just kept lands with an ember ring
  if (studies && !items.length) return null; // the student's Home shows no empty box
  return (
    <MTile as="section" className="hm-kept" data-list={list || undefined} aria-labelledby="kept-h" {...arrive}>
      <div className="hm-kept-head"><h2 id="kept-h" className="t-label">{t('Just kept')}</h2></div>
      {items.length === 0 && <p className="hm-soft">{t('Nothing kept yet. What you keep shows up here.')}</p>}
      {list ? (
        <ul className="hm-kept-list">
          {items.map((k) => {
            const kd = kindOf(k.kind);
            return (
              <MLi key={k.id} data-fresh={fresh.has(k.id) || undefined} {...row}>
                <span className="hm-kind" data-hue={kd.hue} aria-hidden="true"><Icon icon={kd.icon} size={18} /></span>
                <div><Open k={k} today={today} /><When k={k} /></div>
              </MLi>
            );
          })}
        </ul>
      ) : items.map((k, i) => (
        <MDiv key={k.id} className="hm-kept-item" data-main={i === 0 || undefined} data-fresh={fresh.has(k.id) || undefined} {...row}>
          <Open k={k} today={today} />
          <When k={k} />
        </MDiv>
      ))}
      {list && items.length > 0 && <div className="hm-foot"><Btn variant="secondary" className="hm-wide" onClick={() => show('brain')}>{t('See all you kept')}</Btn></div>}
    </MTile>
  );
}
