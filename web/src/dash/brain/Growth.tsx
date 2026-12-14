import { Pause, Play } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useReduced } from '../../hooks';
import { fmt, t } from '../../i18n';
import { useStore } from '../../store';
import { useLayer } from '../layers';
import { route } from '../route';
import { dash } from '../store';
import { bs, growthMonths, setGrowth } from './host';
import { modelOf } from './model';

// The Growth row (Growth mode only): a bar per month of new pages above a range, "1 year" and "All" for the
// span, and Play, which runs the handle through it. The bars are decoration and pointer only; the range
// is the keyboard's way. Play is not offered under reduced motion.
const PLAY_MS = 6000;
const monthName = (k: string) => fmt.date(Date.UTC(+k.slice(0, 4), +k.slice(5, 7) - 1, 1), { month: 'long', year: 'numeric', timeZone: 'UTC' });

export default function Growth() {
  const { mode } = useStore(bs);
  const onBrain = useStore(route).current === 'brain';
  const { home } = useStore(dash);
  const reduced = useReduced();
  const data = useMemo(() => (home ? growthMonths(modelOf(home)) : { months: [] as string[], counts: {} as Record<string, number> }), [home]);
  const [year, setYear] = useState(false);
  const [at, setAt] = useState<string | null>(null); // the chosen month; null: the last of the span
  const [playing, setPlaying] = useState(false);
  const raf = useRef(0);
  const span = useMemo(() => (year ? data.months.slice(-12) : data.months), [year, data]);
  const k = Math.max(0, at && span.includes(at) ? span.indexOf(at) : at && span.length && at < span[0] ? 0 : span.length - 1);
  const month = span[k] ?? null;
  const peak = Math.max(1, ...span.map((m) => data.counts[m] || 0));
  const stop = useCallback(() => { setPlaying(false); cancelAnimationFrame(raf.current); }, []);
  useLayer(playing && onBrain, stop);
  useEffect(() => { if (mode !== 'growth' || reduced || !onBrain) stop(); }, [mode, reduced, onBrain, stop]);
  useEffect(() => stop, [stop]);
  const choose = (m: string | null) => { setAt(m); setGrowth(m); };
  const start = () => {
    if (span.length < 2) return;
    setPlaying(true);
    const t0 = performance.now();
    let last = -1;
    const step = () => {
      const p = Math.min(1, (performance.now() - t0) / PLAY_MS), j = Math.round(p * (span.length - 1));
      if (j !== last) { last = j; choose(span[j]); }
      if (p >= 1) setPlaying(false); else raf.current = requestAnimationFrame(step);
    };
    step();
  };
  if (mode !== 'growth') return null;
  const none = !span.length;
  return (
    <div className="scrub" id="scrub">
      <div className="scrub-bars" aria-hidden="true">
        {span.map((m, i) => (
          <span key={m} className={`sb${i <= k ? ' on' : ''}`} onClick={() => { stop(); choose(m); }}>
            <i style={{ height: data.counts[m] ? Math.max(2, Math.round(32 * data.counts[m] / peak)) : 0 }} />
          </span>
        ))}
      </div>
      <div className="scrub-row">
        <label htmlFor="scrub-range">{t('Up to')}</label>
        <input id="scrub-range" type="range" min={0} max={Math.max(0, span.length - 1)} value={k} disabled={none}
          aria-label={t('Growth: show pages up to this month')} aria-valuetext={month ? monthName(month) : ''}
          onChange={(e) => { stop(); choose(span[+e.target.value] ?? null); }} />
        <output htmlFor="scrub-range">{month ? monthName(month) : ''}</output>
        <span className="scrub-span" role="group" aria-label={t('Span')}>
          <button type="button" className="chip" aria-pressed={year} disabled={none} onClick={() => { stop(); setYear(true); choose(data.months[data.months.length - 1] ?? null); }}>{t('1 year')}</button>
          <button type="button" className="chip" aria-pressed={!year} disabled={none} onClick={() => { stop(); setYear(false); choose(data.months[data.months.length - 1] ?? null); }}>{t('All')}</button>
        </span>
        {!reduced && (
          <button type="button" className="chip" disabled={none} onClick={() => (playing ? stop() : start())}>
            {playing ? <Pause size={14} strokeWidth={1.75} aria-hidden="true" /> : <Play size={14} strokeWidth={1.75} aria-hidden="true" />}
            {playing ? t('Pause') : t('Play')}
          </button>
        )}
      </div>
    </div>
  );
}
