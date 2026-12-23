import { useMemo } from 'react';
import { Roll } from '../../kit';
import { t, tn, tr } from '../../i18n';
import { MTile, useArrive, useLaunchCount } from './arrive';
import { useCtx } from './ctx';
import { weekGrowth } from './glance';

const W = 330, H = 172;

// Your brain grew: the pages the brain took in this week, as a count and the links between them drawn as a small constellation.
// The charcoal tile in both themes (home.css): matte, never glass. The one kept in the last hour is lit in ember.
export default function Grew() {
  const { home, byId } = useCtx();
  const arrive = useArrive();
  const g = useMemo(() => weekGrowth(home, byId), [home, byId]);
  const n = g?.n ?? 0, shownN = useLaunchCount(n);
  if (!n) return null; // no empty box, and never a bare +0
  const at = (i: number) => ({ x: g!.dots[i].x * W, y: g!.dots[i].y * H });
  return (
    <MTile as="section" tone="brain" className="hm-grew" aria-labelledby="grew-h" {...arrive}>
      <h2 id="grew-h" className="t-label hm-grew-l">{t('Your brain grew')}</h2>
      {/* the count and the constellation share a row that wraps: the picture takes the room beside the count, or the line under it, and never crosses it */}
      <div className="hm-grew-row">
        <p className="t-display hm-grew-n" data-count={n}><Roll value={shownN} prefix="+" /></p>
        {g && g.dots.length > 0 && (
          <svg className="hm-sky" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMaxYMid meet" aria-hidden="true" focusable="false">
            {g.links.map(([a, b]) => <line key={`${a}-${b}`} className="hm-link" x1={at(a).x} y1={at(a).y} x2={at(b).x} y2={at(b).y} />)}
            {g.dots.map((d, i) => <circle key={i} className="hm-star" data-hue={d.hue} data-fresh={d.fresh || undefined} cx={at(i).x} cy={at(i).y} r={d.fresh ? 5 : i < 5 ? 4.2 : 3} />)}
          </svg>
        )}
      </div>
      <p className="hm-grew-s">{g && n > 0
        ? (g.topic ? tr('{pages}, most in {topic}', { pages: tn(n, 'new memory kept this week', 'new memories kept this week'), topic: <b data-user-content>{g.topic}</b> }) : tn(n, 'new memory kept this week', 'new memories kept this week'))
        : t('Nothing new this week yet.')}</p>
    </MTile>
  );
}
