import { useLayoutEffect, useRef } from 'react';
import { State } from '../../Board';
import { fmtFull, modelOf, siteWords, stateOf, stateWord, touchedAgo, touchedOf } from './model';
import { t, tn } from '../../i18n';
import { STATE_SHAPE, isDay } from '../home/model';
import { kindWord } from '../search';
import { dash } from '../store';
import { useStore } from '../../store';
import { ctl } from './host';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The hover card, one for the 3D brain, the galaxy and the 2D map: a pointed-at page's title, kind, topic, links, last
// touched, state (a concept's: glyph and word) and next review. It is drawn from the home data (note text is text),
// follows the pointer over `follow` and stays inside the stage it sits in. It is hidden from assistive tech: the keyboard
// reaches a page through the outline and the brain's own live line names the page.
const OFFSET = 14, EDGE = 4;

export default function HoverCard({ id, x, y, follow }: { id: string; x: number; y: number; follow: HTMLElement | null }) {
  const { home } = useStore(dash);
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = ref.current, stage = el?.offsetParent as HTMLElement | null;
    if (!el || !stage) return;
    const place = (px: number, py: number) => {
      const w = el.offsetWidth, h = el.offsetHeight;
      el.style.left = Math.max(EDGE, px + OFFSET + w > stage.clientWidth - EDGE ? px - OFFSET - w : px + OFFSET) + 'px';
      el.style.top = Math.max(EDGE, py + OFFSET + h > stage.clientHeight - EDGE ? py - OFFSET - h : py + OFFSET) + 'px';
    };
    place(x, y);
    if (!follow) return;
    const move = (e: PointerEvent) => { const r = follow.getBoundingClientRect(); place(e.clientX - r.left, e.clientY - r.top); };
    follow.addEventListener('pointermove', move);
    return () => follow.removeEventListener('pointermove', move);
  }, [id, x, y, follow, home]);
  if (!home) return null;
  const m = modelOf(home), p = m.pages.get(id), n: any = !p ? ctl()?.node(id) : null;
  if (!p && !n) return null;
  const lobe = p ? m.clusters.get(p.cluster ?? '') : null, st = p && p.kind === 'concept' ? stateOf(m, p.id) : null;
  const due = p ? m.gn.get(p.id)?.next_due : null, ago = p ? touchedAgo(touchedOf(p), m.day) : '';
  return (
    <div className="brain-tip" aria-hidden="true" ref={ref}>
      <b>{p ? p.title : String(n?.title ?? id)}</b>
      <span className="k">
        {p ? <><span>{kindWord(p.kind)}</span>{lobe && <span>{lobe.title}</span>}<span>{tn(m.deg.get(p.id) || 0, '{n} link', '{n} links')}</span></>
          : siteWords(n ?? {}).map((w, i) => <span key={i}>{w}</span>)}
      </span>
      {p && (ago || st || isDay(due)) && (
        <span className="k">
          {st && <State s={STATE_SHAPE[st] ?? 'off'} word={stateWord(st)} />}
          {isDay(due) && <span>{t('Next review {day}', { day: fmtFull(due) })}</span>}
          {ago && <span>{t('Last touched {when}', { when: ago })}</span>}
        </span>
      )}
    </div>
  );
}
