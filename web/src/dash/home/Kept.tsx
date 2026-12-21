import { useMemo } from 'react';
import { Btn, Icon, Tile } from '../../kit';
import { t } from '../../i18n';
import { readerBus } from '../reader/bus';
import { show } from '../route';
import { useCtx } from './ctx';
import { keptItems, type Kept } from './glance';
import { fmtDay } from './model';
import { isToday, kindOf, kindWord, since } from './words';
import { splitWeekTitle } from './weekTitle';

// What and when: a page's source (or, with none, a small dot in the kind's hue) and the time. The kind word the dot stands for stays as text for a screen reader,
// so "Concept" is not said, or drawn, under every row. With no time the word is drawn: a lone dot says nothing.
function When({ k }: { k: Kept }) {
  const ago = since(k.ts);
  if (k.source || !ago) return <p className="hm-when">{[k.source || kindWord(k.kind), ago].filter(Boolean).join(', ')}</p>;
  return <p className="hm-when"><i className="hm-kmark" data-hue={kindOf(k.kind).hue} aria-hidden="true" /><span className="visually-hidden">{kindWord(k.kind)}, </span>{ago}</p>;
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

// Just kept: the newest pages. The student's Home has the newest one large and one beside it; the memory edition lists four with what each is.
export default function JustKept({ list }: { list?: boolean }) {
  const { home, byId, studies, today } = useCtx();
  const items = useMemo(() => keptItems(home, byId, 4), [home, byId]);
  if (studies && !items.length) return null; // the student's Home shows no empty box
  const head = items[0]?.ts ? (isToday(items[0].ts) ? t('Today') : fmtDay(String(items[0].ts).slice(0, 10))) : '';
  return (
    <Tile as="section" className="hm-kept" data-list={list || undefined} aria-labelledby="kept-h">
      <div className="hm-kept-head"><h2 id="kept-h" className="t-label">{t('Just kept')}</h2>{head && <span className="t-label hm-muted">{head}</span>}</div>
      {items.length === 0 && <p className="hm-soft">{t('Nothing kept yet. What you keep shows up here.')}</p>}
      {list ? (
        <ul className="hm-kept-list">
          {items.map((k) => {
            const kd = kindOf(k.kind);
            return (
              <li key={k.id}>
                <span className="hm-kind" data-hue={kd.hue} aria-hidden="true"><Icon icon={kd.icon} size={18} /></span>
                <div><Open k={k} today={today} /><When k={k} /></div>
              </li>
            );
          })}
        </ul>
      ) : items.map((k, i) => (
        <div key={k.id} className="hm-kept-item" data-main={i === 0 || undefined}>
          <Open k={k} today={today} />
          <When k={k} />
        </div>
      ))}
      {list && items.length > 0 && <div className="hm-foot"><Btn variant="secondary" className="hm-wide" onClick={() => show('brain')}>{t('See all you kept')}</Btn></div>}
    </Tile>
  );
}
