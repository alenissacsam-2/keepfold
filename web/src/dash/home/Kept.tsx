import { useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { Btn, Icon } from '../../kit';
import { t } from '../../i18n';
import { readerBus } from '../reader/bus';
import { show } from '../route';
import { RemoveBtn, useRemoved } from '../remove';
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

// The whole row opens the page: the title button's ::after stretches over the row (home.css), so there is one tab stop and Remove, a sibling above it, is another.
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

// the removed row's button is gone: focus goes to the tile's heading, so a keyboard user keeps their place
const focusHead = () => document.getElementById('kept-h')?.focus({ preventScroll: true });

const MORE = 3; // rows past the first four that a tall tile may show

// How many rows past four the student's Just kept tile has room for. The grid makes it as tall as the Due tile and the plans beside it, so it can stand taller than its own
// rows: it shows the rows that fit and no more (nothing is clipped, and a tile never ends in a hole). The count starts again from four whenever the grid's box changes.
function useRoom(head: RefObject<HTMLElement | null>, on: boolean): number {
  const [room, setRoom] = useState(0), [epoch, setEpoch] = useState(0);
  useLayoutEffect(() => {
    const grid = head.current?.closest<HTMLElement>('.hm-kept')?.parentElement;
    if (!on || !grid) return;
    let first = true; // the observer reports once on start
    const watch = new ResizeObserver(() => { if (first) { first = false; return; } setRoom(0); setEpoch((e) => e + 1); });
    watch.observe(grid);
    return () => watch.disconnect();
  }, [on, head]);
  useLayoutEffect(() => {
    const tile = head.current?.closest<HTMLElement>('.hm-kept');
    const rows = tile?.querySelectorAll<HTMLElement>('.hm-kept-item');
    if (!on || !tile || !rows || rows.length < 4) return;
    const end = rows[rows.length - 1].getBoundingClientRect().bottom, free = tile.getBoundingClientRect().bottom - parseFloat(getComputedStyle(tile).paddingBottom) - end;
    const more = Math.min(MORE - room, Math.floor((free - 1) / rows[3].offsetHeight)); // the fourth row stands for the rest: they are alike
    if (more > 0) setRoom(room + more);
  }, [on, epoch, room, head]);
  return on ? room : 0;
}

// Just kept: the newest pages. The student's Home has the newest one large and the rest under it; the memory edition lists four with what each is.
// A page that is new arrives at the top and the others slide down (arrive.tsx).
export default function JustKept({ list }: { list?: boolean }) {
  const { home, byId, today } = useCtx();
  const arrive = useArrive(), row = useArrive(true);
  const { leaving, gone } = useRemoved();
  const items = useMemo(() => keptItems(home, byId, list ? 4 : 4 + MORE).filter((k) => !gone.includes(k.id)), [home, byId, list, gone]);
  const head = useRef<HTMLDivElement>(null), room = useRoom(head, !list && items.length > 4);
  const shown = list ? items : items.slice(0, 4 + room);
  const fresh = useFresh(items.map((k) => k.id)); // the page just kept lands with an ember ring
  if (!items.length) return null; // no empty box, in either edition
  return (
    <MTile as="section" className="hm-kept" data-list={list || undefined} aria-labelledby="kept-h" {...arrive}>
      <div className="hm-kept-head" ref={head}><h2 id="kept-h" className="t-label" tabIndex={-1}>{t('Just kept')}</h2></div>
      {list ? (
        <ul className="hm-kept-list">
          {items.map((k) => {
            const kd = kindOf(k.kind);
            return (
              <MLi key={k.id} data-fresh={fresh.has(k.id) || undefined} data-leaving={leaving.includes(k.id) || undefined} {...row}>
                <span className="hm-kind" data-hue={kd.hue} aria-hidden="true"><Icon icon={kd.icon} size={18} /></span>
                <div><Open k={k} today={today} /><When k={k} /></div>
                <RemoveBtn id={k.id} title={k.title} done={focusHead} />
              </MLi>
            );
          })}
        </ul>
      ) : shown.map((k, i) => (
        <MDiv key={k.id} className="hm-kept-item" data-main={i === 0 || undefined} data-fresh={fresh.has(k.id) || undefined} data-leaving={leaving.includes(k.id) || undefined} {...row}>
          <Open k={k} today={today} />
          <When k={k} />
          <RemoveBtn id={k.id} title={k.title} done={focusHead} />
        </MDiv>
      ))}
      {list && <div className="hm-foot"><Btn variant="secondary" className="hm-wide" onClick={() => show('brain')}>{t('See all you kept')}</Btn></div>}
    </MTile>
  );
}
