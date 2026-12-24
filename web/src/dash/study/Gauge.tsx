import { useRef } from 'react';
import { Roll } from '../../kit';
import { useEntered } from '../../kit/enter';
import { SEGMENTS } from './model';

// The readiness gauge: SEGMENTS ticks over 270 degrees, the first `lit` in ember and the last of them glowing, the big number (a percent, or a count) in the
// middle. The geometry is the approved picture's (a 236 box, ticks from radius 88 to 104). When Study comes on screen the lit ticks switch on in turn, round the
// dial (study.css, st4-sweep), as the number rolls up beside them.
const C = 118, R = 100, SPAN = 270, START = -225;
const tick = (i: number) => {
  const a = ((START + (i * SPAN) / (SEGMENTS - 1)) * Math.PI) / 180;
  return { x1: C + Math.cos(a) * (R - 12), y1: C + Math.sin(a) * (R - 12), x2: C + Math.cos(a) * (R + 4), y2: C + Math.sin(a) * (R + 4) };
};
const TICKS = Array.from({ length: SEGMENTS }, (_, i) => tick(i));

export default function Gauge({ big, unit = '', lit, label, word }: { big: number; unit?: string; lit: number; label: string; word: string }) {
  const dial = useRef<HTMLDivElement>(null), entered = useEntered(dial);
  return (
    <div ref={dial} className="st4-dial" role="img" aria-label={label}>
      <svg key={entered} viewBox="0 0 236 236" aria-hidden="true" focusable="false" data-sweep={entered > 0 || undefined}>
        {TICKS.map((p, i) => (
          <line key={i} className="st4-tick" data-lit={i < lit || undefined} data-tip={i === lit - 1 || undefined} style={{ ['--ti' as string]: i }} x1={p.x1.toFixed(1)} y1={p.y1.toFixed(1)} x2={p.x2.toFixed(1)} y2={p.y2.toFixed(1)} />
        ))}
      </svg>
      <div className="st4-num" aria-hidden="true">
        <div><b className="t-display"><Roll value={big} suffix={unit} /></b><small>{word}</small></div>
      </div>
    </div>
  );
}
