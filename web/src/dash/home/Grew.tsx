import { useEffect, useMemo, useRef, useState } from 'react';
import { Roll } from '../../kit';
import { t, tn, tr } from '../../i18n';
import { MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { weekGrowth } from './glance';

const W = 200, PAD = 0.14, DUST = 24;
const clamp = (h: number) => Math.min(400, Math.max(60, Math.round(h)));

// A tiny string hash and mulberry32: the same week's pages always draw the same dust, and nothing calls Math.random.
function dustField(seed: string) {
  let a = 2166136261;
  for (let i = 0; i < seed.length; i++) a = Math.imul(a ^ seed.charCodeAt(i), 16777619);
  const next = () => {
    a = (a + 0x6d2b79f5) | 0;
    let x = Math.imul(a ^ (a >>> 15), 1 | a);
    x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x;
    return ((x ^ (x >>> 14)) >>> 0) / 4294967296;
  };
  return Array.from({ length: DUST }, () => ({ x: next(), y: next(), r: 0.9 + 0.7 * next() }));
}

// Your brain grew: the pages the brain took in this week, drawn as a constellation that fills the tile (its height is whatever the grid leaves),
// then the count and the sentence at the foot. The charcoal tile in both themes (home.css): matte, never glass. The one kept in the last hour is lit in ember.
export default function Grew() {
  const { home, byId } = useCtx();
  const arrive = useArrive();
  const g = useMemo(() => weekGrowth(home, byId), [home, byId]);
  const n = g?.n ?? 0;
  const sky = useRef<SVGSVGElement>(null);
  const [H, setH] = useState(120);
  const dust = useMemo(() => dustField(g?.seed ?? ''), [g?.seed]);
  const drawn = !!g && g.dots.length > 0;
  // the picture's box is the viewBox: read its shape, and only redraw when the height moves by 2 or more (no loop)
  useEffect(() => {
    const el = sky.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      const { width, height } = el.getBoundingClientRect();
      if (width > 0) setH((was) => (Math.abs(clamp((W * height) / width) - was) >= 2 ? clamp((W * height) / width) : was));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [drawn]);
  if (!n) return null; // no empty box, and never a bare +0
  const at = (i: number) => ({ x: W * (PAD + (1 - 2 * PAD) * g!.dots[i].x), y: H * (PAD + (1 - 2 * PAD) * g!.dots[i].y) });
  return (
    <MTile as="section" tone="brain" className="hm-grew" aria-labelledby="grew-h" {...arrive}>
      <h2 id="grew-h" className="t-label hm-grew-l">{t('Your brain grew')}</h2>
      {drawn && (
        <svg ref={sky} className="hm-sky" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" aria-hidden="true" focusable="false">
          {dust.map((d, i) => <circle key={i} className="hm-dust" cx={d.x * W} cy={d.y * H} r={d.r} />)}
          {g.links.map(([a, b]) => <line key={`${a}-${b}`} className="hm-link" x1={at(a).x} y1={at(a).y} x2={at(b).x} y2={at(b).y} />)}
          {g.dots.map((d, i) => <circle key={i} className="hm-star" data-hue={d.hue} data-fresh={d.fresh || undefined} cx={at(i).x} cy={at(i).y} r={d.fresh ? 5 : i < 5 ? 4.2 : 3} />)}
        </svg>
      )}
      <div className="hm-grew-row">
        <p className="t-display hm-grew-n" data-count={n}><Roll value={n} prefix="+" /></p>
      </div>
      <p className="hm-grew-s">{g && n > 0
        ? (g.topic ? tr('{pages}, most in {topic}', { pages: tn(n, 'new memory kept this week', 'new memories kept this week'), topic: <b data-user-content>{g.topic}</b> }) : tn(n, 'new memory kept this week', 'new memories kept this week'))
        : t('Nothing new this week yet.')}</p>
    </MTile>
  );
}
