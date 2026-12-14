import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react';
import { Board } from '../../Board';
import { t, tn } from '../../i18n';
import { useChartTip } from '../chartTip';
import { KIND_WORD } from '../home/Boards';
import { CtxProvider, useCtx, useHome } from '../home/ctx';
import { MON, fmtMonth, isDay } from '../home/model';
import { DashRow, PageLink, RegionChip } from '../home/ui';
import type { Page } from '../store';

// The Timeline tab (R23): pages by the day they were written, as a grid of dots. It calls no API.
// Count bins use two channels, size and tone, all on the sheet (no hue): none, 1 to 2, 3 to 7, 8 or more.
const bin = (n: number) => (n >= 8 ? 3 : n >= 3 ? 2 : n >= 1 ? 1 : 0);
const pad = (n: number) => String(n).padStart(2, '0');
const dayWord = (day: string) => `${+day.slice(8, 10)} ${MON[+day.slice(5, 7) - 1]} ${day.slice(0, 4)}`;
const label = (day: string, n: number) => t('{day}, {pages}', { day: dayWord(day), pages: n ? tn(n, '{n} page', '{n} pages') : t('no pages') });
const dim = (key: string) => new Date(Date.UTC(+key.slice(0, 4), +key.slice(5, 7), 0)).getUTCDate();
const SRC: [string, (p: Page) => boolean][] = [
  ['Claude', (p) => p.source === 'Claude'], ['Gemini', (p) => p.source === 'Gemini'], ['Perplexity', (p) => p.source === 'Perplexity'],
  ['YouTube', (p) => p.source === 'YouTube' || p.source === 'NotebookLM'], [t('notes'), (p) => p.kind === 'note'], [t('journal'), (p) => p.kind === 'journal'],
];
const DAYS = Array.from({ length: 31 }, (_, i) => i + 1);
// the weekly view: five Monday-to-Sunday cards on one fixed scale (one line is LINES-capped pages for every week, so weeks compare at a glance)
const WEEKS = 5, LINES = 12, WD = [t('Mon'), t('Tue'), t('Wed'), t('Thu'), t('Fri'), t('Sat'), t('Sun')];
const ymd = (d: Date) => d.toISOString().slice(0, 10);
const addDays = (day: string, n: number) => ymd(new Date(Date.parse(day + 'T00:00:00Z') + n * 864e5));
const monday = (day: string) => addDays(day, -((new Date(day + 'T00:00:00Z').getUTCDay() + 6) % 7));
const span = (a: string, b: string) => t('{from} to {to}', { from: a.slice(5, 7) === b.slice(5, 7) ? String(+a.slice(8, 10)) : dayWord(a).slice(0, -5), to: dayWord(b).slice(0, -5) });

function Dot({ n }: { n: number }) {
  return <span className={`dot dot-${bin(n)}`} aria-hidden="true" />;
}

function Body() {
  const c = useCtx();
  const tip = useChartTip();
  const byDay = useMemo(() => {
    const m = new Map<string, Page[]>();
    for (const p of c.home.pages) {
      if (!isDay(p.date)) continue;
      const d = String(p.date).slice(0, 10);
      m.set(d, [...(m.get(d) ?? []), p]);
    }
    return m;
  }, [c.home.pages]);
  const days = useMemo(() => [...byDay.keys()].sort(), [byDay]);
  const grid = useRef<HTMLTableElement>(null);
  const listH = useRef<HTMLHeadingElement>(null);
  const [active, setActive] = useState('');
  const [picked, setPicked] = useState<{ day: string; seq: number } | null>(null);

  const last = days.length ? (days[days.length - 1] > c.today ? c.today : days[days.length - 1]) : '';
  const months: string[] = [];
  if (last) {
    let y = +last.slice(0, 4), m = +last.slice(5, 7);
    const first = days[0].slice(0, 7);
    while (months.length < 48) {
      const key = `${y}-${pad(m)}`;
      months.push(key);
      if (key <= first) break;
      if (--m === 0) { m = 12; y--; }
    }
  }
  // the one Tab stop: the cell last used, else the newest day; it survives a live update
  const stop = active && months.includes(active.slice(0, 7)) ? active : last;

  // Enter on a day with pages lists it: instantly (no scroll animation), and the list's heading takes the focus
  useEffect(() => {
    if (!picked) return;
    listH.current?.scrollIntoView({ block: 'nearest', behavior: 'instant' });
    listH.current?.focus({ preventScroll: true });
  }, [picked?.seq]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!byDay.size) return <p className="dnote">{t('No dated pages yet. Import your chats or keep a journal and they appear here.')}</p>;

  const pick = (day: string) => { if (byDay.get(day)?.length) setPicked((p) => ({ day, seq: (p?.seq ?? 0) + 1 })); };
  const move = (day: string) => {
    setActive(day);
    grid.current?.querySelector<HTMLElement>(`[data-day="${day}"]`)?.focus();
  };
  const onKey = (e: KeyboardEvent, day: string) => {
    const key = day.slice(0, 7), d = +day.slice(8, 10), r = months.indexOf(key);
    const at = (row: number, dd: number) => (months[row] ? `${months[row]}-${pad(Math.min(dd, dim(months[row])))}` : day);
    const to: Record<string, string> = {
      ArrowLeft: at(r, Math.max(1, d - 1)), ArrowRight: at(r, d + 1), ArrowUp: at(r - 1, d), ArrowDown: at(r + 1, d), Home: at(r, 1), End: at(r, 31),
    };
    if (to[e.key]) { e.preventDefault(); move(to[e.key]); } else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(day); }
  };

  const shown = picked && byDay.get(picked.day);
  const start = monday(last);
  const weeks = Array.from({ length: WEEKS }, (_, i) => {
    const from = addDays(start, -7 * i);
    return { from, days: Array.from({ length: 7 }, (_, d) => { const day = addDays(from, d); return { day, n: byDay.get(day)?.length ?? 0 }; }) };
  });
  const top = Math.max(1, ...weeks.flatMap((w) => w.days.map((d) => d.n)));
  const per = Math.ceil(top / LINES); // pages per line, the same for every week
  const groups = new Map<string, Page[]>();
  for (const p of shown ?? []) {
    const k = String(p.source || KIND_WORD[p.kind] || p.kind);
    groups.set(k, [...(groups.get(k) ?? []), p]);
  }
  const journal = (key: string) => c.home.pages.find((p) => p.kind === 'journal' && p.id.startsWith(key));

  return (
    <>
      <p className="muted tl-lead">{months.length === 48 ? t('Pages by the day they were written, newest month first (the last 48 months). Every month uses the same scale.') : t('Pages by the day they were written, newest month first. Every month uses the same scale.')}</p>
      <section className="tl-weeks" id="b-weeks" aria-labelledby="b-weeks-h">
        <h2 className="tl-wh" id="b-weeks-h">{t('Last five weeks')}</h2>
        <p className="muted tl-wkey tabular">{per > 1 ? t('One line is {pages}, the same in every week.', { pages: tn(per, '{n} page', '{n} pages') }) : t('One line is one page, the same in every week.')}</p>
        {weeks.map((w, wi) => {
          const total = w.days.reduce((a, d) => a + d.n, 0);
          const mk = w.from.slice(0, 7), month = wi === 0 || weeks[wi - 1].from.slice(0, 7) !== mk;
          return (
            <Fragment key={w.from}>
              {month && <h3 className="tl-month">{`${MON[+mk.slice(5, 7) - 1]} ${mk.slice(0, 4)}`}</h3>}
            <section className="board tl-week" aria-label={span(w.from, addDays(w.from, 6))}>
              <div className="tl-wgrid" role="group" aria-label={t('Pages per day')}>
                {w.days.map((d, i) => {
                  const lines = Math.ceil(d.n / per), future = d.day > c.today;
                  const inner = (
                    <>
                      <span className="tl-wstack" aria-hidden="true">{d.n ? Array.from({ length: lines }, (_, k) => <i key={k} />) : future ? null : <b />}</span>
                      <span className="tl-wd">{WD[i]}</span>{' '}
                      <span className="tl-wn tabular">{+d.day.slice(8, 10)}</span>
                    </>
                  );
                  return d.n ? (
                    <button key={d.day} type="button" className="tl-wcell" data-wday={d.day} data-today={d.day === c.today ? '' : undefined} aria-label={t('{weekday} {day}, {label}', { weekday: WD[i], day: +d.day.slice(8, 10), label: label(d.day, d.n) })} onClick={() => pick(d.day)}>{inner}</button>
                  ) : (
                    <span key={d.day} className="tl-wcell" data-today={d.day === c.today ? '' : undefined} role="img" aria-label={t('{weekday} {day}, {label}', { weekday: WD[i], day: +d.day.slice(8, 10), label: label(d.day, 0) })}>{inner}</span>
                  );
                })}
              </div>
              <div className="tl-wfoot"><span className="tabular">{span(w.from, addDays(w.from, 6))}</span><span className="tabular">{tn(total, '{n} page', '{n} pages')}</span></div>
            </section>
            </Fragment>
          );
        })}
      </section>
      <Board id="b-activity" title={t('Activity')} note={t('{days} with dated pages', { days: tn(byDay.size, '{n} day', '{n} days') })}>
        <div className="hg-wrap">
          <table className="hg" role="grid" aria-label={t('Pages per day, one row per month')} ref={grid}>
            <thead>
              <tr>
                <th scope="col"><span className="visually-hidden">{t('Month')}</span></th>
                {DAYS.map((d) => <th key={d} scope="col" className="hg-d tabular" style={{ '--c': d } as CSSProperties}>{d}</th>)}
                <th scope="col" className="hg-total">{t('Total')}</th>
              </tr>
            </thead>
            <tbody>
              {months.map((key) => {
                let total = 0;
                const cells = DAYS.map((d) => {
                  if (d > dim(key)) return <td key={d} className="hg-off" aria-hidden="true" />;
                  const day = `${key}-${pad(d)}`, n = byDay.get(day)?.length ?? 0, text = label(day, n);
                  total += n;
                  return (
                    <td
                      key={d} role="gridcell" className="hg-c" style={{ '--c': d } as CSSProperties} data-day={day} tabIndex={day === stop ? 0 : -1} aria-label={text}
                      aria-selected={picked?.day === day ? true : undefined}
                      onFocus={(e) => { setActive(day); tip.show(e.currentTarget, text); }} onBlur={tip.hide}
                      onPointerEnter={(e) => tip.show(e.currentTarget, text)} onPointerLeave={tip.hide}
                      onClick={() => { setActive(day); pick(day); }} onKeyDown={(e) => onKey(e, day)}
                    ><Dot n={n} /></td>
                  );
                });
                return (
                  <tr key={key}>
                    <th scope="row" className="hg-m">{fmtMonth(key + '-01')}</th>
                    {cells}
                    <td className="hg-total tabular">{total}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="hg-key">
          {([[0, t('None')], [1, t('1 to 2')], [3, t('3 to 7')], [8, t('8 or more')]] as const).map(([n, w]) => <span key={n} className="hg-k"><Dot n={n} />{w}</span>)}
          <span>{t('Pick a day to list its pages.')}</span>
        </div>
      </Board>
      {tip.node}
      {picked && shown && (
        <section className="board tl-day" aria-labelledby="tl-day-h">
          <div className="board-band">
            <h3 id="tl-day-h" tabIndex={-1} ref={listH}>{dayWord(picked.day)}</h3>
            <span className="board-note">{tn(shown.length, '{n} page', '{n} pages')}</span>
          </div>
          {[...groups].map(([k, ps]) => (
            <div key={k}>
              <h4 className="tl-grp">{k}</h4>
              {ps.map((p) => <DashRow key={p.id} id={p.id} title={p.title} sub={p.summary || KIND_WORD[p.kind] || p.kind} left={<RegionChip lobe={p.cluster} />} brainId={p.id} />)}
            </div>
          ))}
        </section>
      )}
      <Board id="b-months" title={t('Months')}>
        <ul className="months">
          {months.map((key) => {
            const ps = days.filter((d) => d.startsWith(key)).flatMap((d) => byDay.get(d)!);
            if (!ps.length) return null;
            const jr = journal(key);
            return (
              <li key={key}>
                <span className="m">{fmtMonth(key + '-01')}</span>
                {SRC.map(([w, f]) => { const n = ps.filter(f).length; return n ? <span key={w} className="muted tabular">{t('{kind} {n}', { kind: w, n: String(n) })}</span> : null; })}
                {jr && <PageLink id={jr.id} className="">{t('Journal')}</PageLink>}
                {c.byId.has('youtube-' + key) && <PageLink id={'youtube-' + key} className="">{t('YouTube month')}</PageLink>}
              </li>
            );
          })}
        </ul>
      </Board>
    </>
  );
}

export default function Timeline() {
  const home = useHome();
  return home ? <CtxProvider home={home}><Body /></CtxProvider> : null;
}
