import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { Board } from '../../Board';
import Button from '../../Button';
import { useChartTip } from '../chartTip';
import { DAY, floorMonth, linear, monthTicks, monthsBetween, tickStep, utcDay } from '../scale';
import { t, tn } from '../../i18n';
import { MON, fmtDay } from '../home/model';
import { Empty, Foot, PageLink, RegionChip } from '../home/ui';
import { useCtx } from '../home/ctx';
import { readerBus } from '../reader/bus';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The Mind Mirror (R27a): each line about you or decision and what replaced it, one lane per chain on a
// month axis, or the same as a list. A replaced line is a thin ink bar, the current line a filled dot.
type Version = { id: string; page: string; text: string; from: string; until: string | null; open_start: boolean; status: 'live' | 'past' | 'retired' };
type Chain = { kind: string; page: string; versions: Version[] };

const SHOWN = 8, LANE = 36, AXIS = 24, PAD = 12, HIT = 24;
const fullDay = (s: string) => `${fmtDay(s)} ${s.slice(0, 4)}`;
const range = (v: Version) => t('{from} to {until}', { from: v.open_start ? t('an unknown day') : fullDay(v.from), until: v.until ? fullDay(v.until) : t('now') });

// what a bar says (its accessible name), as a sentence the eye and the ear both get
function say(v: Version) {
  if (v.status === 'live') return v.open_start ? t('Current: {text}', { text: v.text }) : t('Current since {day}: {text}', { day: fullDay(v.from), text: v.text });
  const day = fullDay(v.until || v.from);
  return v.status === 'retired' ? t('Retired on {day}: {text}', { day, text: v.text }) : t('Replaced on {day}: {text}', { day, text: v.text });
}

export default function MindMirror({ chains }: { chains: Chain[] }) {
  // the list is the default on a narrow screen, chosen once (a resize never flips it under the reader)
  const [list, setList] = useState(() => window.matchMedia('(max-width: 559.98px)').matches);
  const [all, setAll] = useState(false);
  const body = useRef<HTMLDivElement>(null);
  const grew = useRef(false);
  const shown = all ? chains : chains.slice(0, SHOWN);
  // "Show all N" takes the button away: the first row it showed takes the focus
  useEffect(() => {
    if (!all || !grew.current) return;
    grew.current = false;
    body.current?.querySelector<HTMLElement>('[data-first]')?.focus();
  }, [all]);
  if (!chains.length) {
    return <Board id="b-mind" title={t('Lines and decisions you replaced')}><Empty>{t('Nothing has changed yet. When you revise a line about you or replace a decision, both versions show here.')}</Empty></Board>;
  }
  // no aria-pressed: the words already flip, as on Pin and Mute (701d937d)
  const toggle = <Button onClick={() => setList(!list)}>{list ? t('Show as a timeline') : t('Show as a list')}</Button>;
  return (
    <Board id="b-mind" title={t('Lines and decisions you replaced')} note={tn(chains.length, '{n} change', '{n} changes')} action={toggle}>
      <div ref={body}>{list ? <MmList shown={shown} /> : <MmLanes shown={shown} />}</div>
      {shown.length < chains.length && (
        <Foot><button type="button" className="linkbtn" onClick={() => { grew.current = true; setAll(true); }}>{t('Show all {n}', { n: String(chains.length) })}</button></Foot>
      )}
    </Board>
  );
}

function MmList({ shown }: { shown: Chain[] }) {
  const c = useCtx();
  return (
    <ul className="mm-list">
      {shown.map((ch, i) => (
        <li key={ch.page + ':' + ch.versions[0].id} data-first={i === SHOWN ? '' : undefined} tabIndex={i === SHOWN ? -1 : undefined}>
          <div className="mm-head">
            <PageLink id={ch.page}>{c.byId.get(ch.page)?.title ?? ch.page}</PageLink>
            <RegionChip lobe={c.byId.get(ch.page)?.cluster} />
          </div>
          <ol className="mm-chain">
            {ch.versions.map((v) => (
              <li key={v.id + v.from}>
                <span>{v.text}</span>
                <span className="brow-sub">{v.status === 'retired' ? t('{range}, retired', { range: range(v) }) : range(v)}</span>
              </li>
            ))}
          </ol>
        </li>
      ))}
    </ul>
  );
}

function MmLanes({ shown }: { shown: Chain[] }) {
  const c = useCtx();
  const tip = useChartTip();
  const track = useRef<HTMLDivElement>(null);
  const bars = useRef(new Map<string, HTMLButtonElement>());
  const [W, setW] = useState(0);
  const [active, setActive] = useState('');
  // the track's width, now and on every resize; bars keep their keys, so a redraw keeps the focused one
  useLayoutEffect(() => {
    const el = track.current;
    if (!el) return;
    const read = () => { const w = el.clientWidth; if (w) setW(w); };
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const hi = utcDay(c.today);
  const geo = useMemo(() => {
    const first = Math.min(...shown.flatMap((ch) => ch.versions.map((v) => utcDay(v.from))));
    const back = new Date(hi);
    const lo = floorMonth(Math.min(first, Date.UTC(back.getUTCFullYear(), back.getUTCMonth() - 1, back.getUTCDate())));
    return { lo };
  }, [shown, hi]);
  const x0 = PAD, x1 = W - PAD;
  const ok = x1 - x0 >= 40;
  const x = (at: number) => x0 + linear(geo.lo, hi, x1 - x0)(Math.min(Math.max(at, geo.lo), hi));
  const ticks = ok ? monthTicks(geo.lo, hi, tickStep(x1 - x0, monthsBetween(geo.lo, floorMonth(hi)))) : [];
  const keys = shown.map((ch, li) => ch.versions.map((v, vi) => `${li}:${vi}:${v.id}`));
  const first = keys.flat()[0];
  const cur = keys.flat().includes(active) ? active : first;

  const go = (li: number, vi: number) => {
    const row = keys[Math.max(0, Math.min(keys.length - 1, li))];
    const k = row[Math.max(0, Math.min(row.length - 1, vi))];
    setActive(k);
    bars.current.get(k)?.focus();
  };
  const onKey = (e: KeyboardEvent, li: number, vi: number) => {
    const last = keys[li].length - 1;
    const to: Record<string, [number, number]> = {
      ArrowLeft: [li, vi - 1], ArrowRight: [li, vi + 1], ArrowUp: [li - 1, vi], ArrowDown: [li + 1, vi], Home: [li, 0], End: [li, last],
    };
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); tip.hide(); readerBus.open(shown[li].versions[vi].page); return; }
    if (!to[e.key]) return;
    e.preventDefault();
    go(...to[e.key]);
  };

  return (
    <div className="mm" data-w={W}>
      <div className="mm-axisrow">
        <div className="mm-lab" />
        <div className="mm-track mm-axis" ref={track} aria-hidden="true">
          {ticks.map((tick, i) => {
            const d = new Date(tick);
            return <span key={tick} className="mm-tick" style={{ left: x(tick) }}>{MON[d.getUTCMonth()] + (i === 0 || d.getUTCMonth() === 0 ? ' ' + d.getUTCFullYear() : '')}</span>;
          })}
        </div>
      </div>
      {shown.map((ch, li) => {
        let end = -Infinity;
        return (
          <div className="mm-lane" key={ch.page + ':' + ch.versions[0].id} role="group" aria-label={c.byId.get(ch.page)?.title ?? ch.page}>
            <div className="mm-lab"><RegionChip lobe={c.byId.get(ch.page)?.cluster} /></div>
            <div className="mm-track" style={{ height: LANE }}>
              {ok && <span className="mm-base" aria-hidden="true" />}
              {ok && ch.versions.map((v, vi) => {
                const k = keys[li][vi], live = v.status === 'live';
                const a = live ? x(hi) : Math.max(x(utcDay(v.from)), end + 2);
                const z = live ? a : Math.max(v.until ? x(utcDay(v.until)) : x1, a + 4);
                if (!live) end = z;
                const w = live ? HIT : Math.max(HIT, z - a);
                const parts = (
                  <>
                    <div>{v.text}</div>
                    <div className="k">{v.status === 'retired' ? t('from {range}, then retired', { range: range(v) }) : t('from {range}', { range: range(v) })}</div>
                    <div className="k">{c.byId.get(v.page)?.title ?? v.page}</div>
                  </>
                );
                return (
                  <button
                    key={k} type="button" className={`mm-bar mm-${v.status}`} ref={(el) => { if (el) bars.current.set(k, el); else bars.current.delete(k); }}
                    tabIndex={k === cur ? 0 : -1} aria-label={say(v)} data-first={li === SHOWN && vi === 0 ? '' : undefined}
                    style={{ left: (live ? a : (a + z) / 2) - w / 2, width: w }}
                    onClick={() => { tip.hide(); readerBus.open(v.page); }}
                    onFocus={(e) => { setActive(k); tip.show(e.currentTarget, parts); }} onBlur={tip.hide}
                    onPointerEnter={(e) => tip.show(e.currentTarget, parts)} onPointerLeave={tip.hide}
                    onKeyDown={(e) => onKey(e, li, vi)}
                  >
                    <span className="mm-mark" style={live ? undefined : { width: z - a }} />
                  </button>
                );
              })}
            </div>
          </div>
        );
      })}
      {tip.node}
    </div>
  );
}
