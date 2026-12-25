import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Tile } from '../kit';
import { api } from '../api';
import { fmt, t, tn } from '../i18n';
import Tip from '../Tip';
import { MON } from '../dash/home/model';
import ShareCard from './ShareCard';
import './activity.css';

/* The last 12 weeks, a square a day: memories kept, reviews done and lessons logged (GET /api/activity, a fold over the event log). One hue in four fixed
   steps (0, 1-2, 3-7, 8 or more), the same in every month; an empty day is quiet, never a miss. The grid is one tab stop and the arrow keys move
   over the days; a day's words are its accessible name and its tip. */

type Day = { day: string; kept: number; reviews: number; lessons: number; level: number };
type Grid = { today: string; weeks: number; days: Day[] };
const ROWS = 7;
const STEPS = ['0', '1–2', '3–7', '8+']; // the fixed steps, as the legend says them
const WEEKDAY = [t('Sun'), t('Mon'), t('Tue'), t('Wed'), t('Thu'), t('Fri'), t('Sat')]; // the left labels, by getUTCDay

const at = (day: string, opts: Intl.DateTimeFormatOptions) => fmt.date(day + 'T12:00', opts) || day; // noon keeps a day off a time-zone edge

/** "Tue 3 Dec: 5 kept, 2 reviews"; a day with nothing says so plainly. */
function words(d: Day): string {
  const day = at(d.day, { weekday: 'short', day: 'numeric', month: 'short' });
  if (d.level === 0) return t('{day}: no activity', { day });
  const parts = [t('{n} kept', { n: d.kept }), tn(d.reviews, '{n} review', '{n} reviews'), ...(d.lessons ? [tn(d.lessons, '{n} lesson', '{n} lessons')] : [])];
  return t('{day}: {parts}', { day, parts: parts.join(', ') });
}

/** The week columns that start a month, so the month's name sits over its first week (the first column's name is dropped when the next column has one). */
function monthAt(days: Day[], weeks: number): (string | null)[] {
  const first = Array.from({ length: weeks }, (_, c) => (c * ROWS < days.length ? days[c * ROWS].day : null));
  const starts = first.map((d, c) => (d && (c === 0 || d.slice(5, 7) !== first[c - 1]?.slice(5, 7)) ? d : null));
  if (starts[1]) starts[0] = null;
  return starts.map((d) => (d ? MON[+d.slice(5, 7) - 1] : null));
}

function Heat({ g }: { g: Grid }) {
  const { days, weeks } = g;
  const [on, setOn] = useState(days.length - 1); // the one tab stop: today
  const cells = useRef<(HTMLElement | null)[]>([]);
  const move = (e: KeyboardEvent, i: number) => {
    const to = { ArrowRight: i + ROWS, ArrowLeft: i - ROWS, ArrowDown: i + 1, ArrowUp: i - 1 }[e.key];
    if (to === undefined || to < 0 || to >= days.length || (e.key === 'ArrowDown' && i % ROWS === ROWS - 1) || (e.key === 'ArrowUp' && i % ROWS === 0)) return;
    e.preventDefault();
    setOn(to);
    cells.current[to]?.focus();
  };
  const months = monthAt(days, weeks);
  return (
    <div className="wa-grid" role="grid" aria-label={t('Activity in the last 12 weeks')} aria-rowcount={ROWS} aria-colcount={weeks}>
      <div className="wa-row wa-months" aria-hidden="true">
        <span />
        {months.map((m, c) => <span key={c} className="wa-m" style={{ gridColumn: c + 2 }}>{m}</span>)}
      </div>
      {Array.from({ length: ROWS }, (_, r) => (
        <div key={r} className="wa-row" role="row">
          <span className="wa-wd" aria-hidden="true">{[0, 2, 4].includes(r) && days[r] ? WEEKDAY[new Date(days[r].day + 'T00:00:00Z').getUTCDay()] : ''}</span>
          {Array.from({ length: weeks }, (_, c) => {
            const i = c * ROWS + r, d = days[i];
            if (!d) return <span key={c} className="wa-c" data-future="" aria-hidden="true" />; // this week's days that have not come yet
            const label = words(d);
            return (
              <Tip key={c} label={label} side="top">
                <div ref={(el) => { cells.current[i] = el; }} className="wa-c" role="gridcell" data-day={d.day} data-l={d.level} aria-label={label} tabIndex={i === on ? 0 : -1} onFocus={() => setOn(i)} onKeyDown={(e) => move(e, i)} />
              </Tip>
            );
          })}
        </div>
      ))}
    </div>
  );
}

export default function Activity({ dep }: { dep: unknown }) {
  const [g, setG] = useState<Grid | null | undefined>(undefined); // undefined: still loading; null: not available (the panel is left out)
  useEffect(() => {
    let live = true;
    api('/api/activity').then((r) => live && setG(r && Array.isArray(r.days) && r.days.length ? r : null), () => live && setG(null));
    return () => {
      live = false;
    };
  }, [dep]);
  if (g === null) return null;
  return (
    <Tile as="section" id="activity" className="wu-panel wa" data-wide aria-labelledby="activity-h">
      <div className="wu-head">
        <h2 id="activity-h" className="t-title">{t('Last 12 weeks')}</h2>
        <span className="wu-note">{t('Memories kept, reviews and lessons each day')}</span>
      </div>
      {g ? <Heat g={g} /> : <div className="wa-skel" aria-hidden="true" />}
      <div className="wa-foot">
        <ul className="wa-legend" aria-hidden="true">
          {STEPS.map((s, l) => <li key={s}><i className="wa-c" data-l={l} />{s}</li>)}
        </ul>
        <ShareCard />
      </div>
    </Tile>
  );
}
