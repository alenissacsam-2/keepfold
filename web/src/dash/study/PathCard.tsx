import { Fragment, useId } from 'react';
import { ChevronRight } from 'lucide-react';
import { Ring, Tile } from '../../kit';
import { t, tn } from '../../i18n';
import type { PathRow } from '../store';
import { cardStreak, countsLine } from './paths';
import { isEnded, metaLine, nextLine, pathTitle, stepsOf, stepsTicked, whereLine } from './pathwords';

// One learning path on the overview: a link to its page (#study/<id>), so a keyboard and a screen reader get a list of links. The
// ring is the path's Solid share of its concepts; a thin bar under the title is the steps ticked, when the path has steps. A finished
// path is dimmed. On a phone the card is a full-width row: ring, title, one line, a chevron.

export const pathHref = (id: string) => `#study/${encodeURIComponent(id)}`;

export default function PathCard({ p, today }: { p: PathRow; today: string }) {
  const uid = useId(), c = countsLine(p), s = stepsOf(p), ended = isEnded(p), streak = cardStreak(p);
  const lines = [whereLine(p), nextLine(p, today), metaLine(p)].filter((x): x is string => !!x);
  return (
    <Tile as="li" className="st4-path" data-ended={ended || undefined} data-kind={p.kind}>
      <a className="st4-path-a" href={pathHref(p.id)} aria-labelledby={c.total ? `${uid}-p ${uid}-t ${uid}-d` : `${uid}-t ${uid}-d`}>
        <span className="st4-path-top">
          <span className="st4-ringbox">{c.total ? <Ring value={c.solidPct} size={44} label={t('{pct}% solid', { pct: c.solidPct })} /> : <Ring value={0} size={44} />}{c.total > 0 && <b id={`${uid}-p`} className="st4-pct t-data">{c.solidPct}%</b>}</span>
          <span id={`${uid}-t`} className="t-title st4-path-t" data-user-content>{pathTitle(p)}</span>
          <ChevronRight className="st4-path-chev" size={20} aria-hidden="true" />
        </span>{' '}
        {s.total > 0 && (
          <span className="st4-steps" role="img" aria-label={stepsTicked(s.done, s.total)}><i style={{ width: `${Math.round((100 * s.done) / s.total)}%` }} /></span>
        )}
        <span id={`${uid}-d`} className="st4-path-d">
          {lines.map((l, i) => <Fragment key={i}>{i > 0 && ' '}<span className={i === lines.length - 1 ? 'st4-path-m' : 'st4-path-l'} data-user-content>{l}</span></Fragment>)}
          {streak > 0 && <>{' '}<span className="st4-path-s">{tn(streak, '{n}-day streak', '{n}-day streak')}</span></>}
        </span>
      </a>
    </Tile>
  );
}
