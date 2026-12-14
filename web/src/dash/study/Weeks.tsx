import { useEffect, useRef, useState } from 'react';
import { useChartTip } from '../chartTip';
import { t, tn } from '../../i18n';
import { fmtDay } from '../home/model';
import { linear } from '../scale';

// Answers per week: one series, vertical bars in data slot 1 on the baseline, 4 px rounded data ends, 2 px gaps,
// week labels under them, the value of the tallest bar on top. The SVG is one image with a sentence; the
// "Show the numbers" table under it is the keyboard path, so the bars are not tab stops.
export type Week = { start: string; answers: number };
const H = 200, M = { t: 24, r: 8, b: 28, l: 8 };

// a bar with only its two top corners rounded
function barPath(x: number, w: number, base: number, h: number): string {
  const r = Math.min(4, w / 2, h), top = base - h;
  return `M${x},${base}V${top + r}Q${x},${top} ${x + r},${top}H${x + w - r}Q${x + w},${top} ${x + w},${top + r}V${base}Z`;
}

export default function Weeks({ weeks }: { weeks: Week[] }) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(640);
  const tip = useChartTip();
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const fit = () => setW(Math.max(160, Math.floor(el.clientWidth)));
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const n = weeks.length, plotW = w - M.l - M.r, plotH = H - M.t - M.b, base = M.t + plotH;
  const max = Math.max(1, ...weeks.map((d) => d.answers));
  const x = linear(0, Math.max(1, n), plotW), y = linear(0, max, plotH);
  const slot = x(1), gap = 2, step = slot >= 48 ? 1 : 2;
  const tallest = weeks.reduce((best, d, i) => (d.answers > weeks[best].answers ? i : best), 0);
  const summary = t('Graded answers per week, last 8 weeks: {list}', { list: weeks.map((d) => `${fmtDay(d.start)} ${d.answers}`).join(', ') });
  return (
    <div className="wk" ref={box}>
      <svg width={w} height={H} viewBox={`0 0 ${w} ${H}`} role="img" aria-label={summary}>
        <line className="wk-base" x1={M.l} x2={w - M.r} y1={base} y2={base} />
        {weeks.map((d, i) => {
          const bx = M.l + x(i) + gap / 2, bw = Math.max(1, slot - gap), h = y(d.answers);
          const parts = <>{t('Week of {day}: {answers}', { day: fmtDay(d.start), answers: tn(d.answers, '{n} answer', '{n} answers') })}</>;
          return (
            <g key={d.start}>
              {h > 0 && <path className="wk-bar" d={barPath(bx, bw, base, h)} />}
              <rect className="wk-hit" x={bx} y={M.t} width={bw} height={plotH} onPointerEnter={(e) => tip.show(e.currentTarget, parts)} onPointerLeave={tip.hide} />
              {i % step === 0 && <text className="wk-lab" x={bx + bw / 2} y={H - 8} textAnchor="middle">{fmtDay(d.start)}</text>}
              {i === tallest && d.answers > 0 && <text className="wk-top" x={bx + bw / 2} y={base - h - 6} textAnchor="middle">{d.answers}</text>}
            </g>
          );
        })}
      </svg>
      {tip.node}
      <details className="wk-nums">
        <summary>{t('Show the numbers')}</summary>
        <table>
          <thead><tr><th scope="col">{t('Week')}</th><th scope="col">{t('Answers')}</th></tr></thead>
          <tbody>{weeks.map((d) => <tr key={d.start}><th scope="row">{fmtDay(d.start)}</th><td className="tabular">{d.answers}</td></tr>)}</tbody>
        </table>
      </details>
    </div>
  );
}
