import { ChevronRight } from 'lucide-react';
import { useState } from 'react';
import { State } from '../../Board';
import { STATE_SHAPE, regionColor } from '../home/model';
import { useStore } from '../../store';
import { t, tn } from '../../i18n';
import { dash } from '../store';
import { bs, ctl, engine } from './host';
import { MODE_LINES, SHAPES, modelOf, ringWords, STATES, stateWord } from './model';

// Under the stage: the legend. Activity (and the 2D map and the List): one row per topic with its swatch, its name and its
// page count; Mastery: the five states, each a glyph, a word and a swatch; Growth: today's growth text; every lens of the 3D
// views then says what the rays on a hovered page are. A swatch only
// separates neighbours: the name is always beside it, and the outline lists every topic. First visit it opens only on a
// window of at least 1300 x 900, then it remembers `keepfold.legend`.
const KEY = 'keepfold.legend';
const SHOWN = 16;
// the map's shape words, one phrase each (the shape name doubles as a class, so it stays English in the key logic)
const SHAPE_LINES: Record<string, string> = {
  chat: t('Triangle: a saved chat'), decision: t('Diamond: a decision'), project: t('Hexagon: a project'), note: t('Square: a note'), concept: t('Circle: a concept'),
};
// the states by lightness on the stage (S-8); the two without a mastery are drawn as a hollow ring in the brain's neutral
const STATE_INK: Record<string, string> = { solid: '#f6f2ea', learning: '#b9b1a1', needs_refresh: '#8f8676', unverified: '#8b93a1', not_started: '#8b93a1' };

/** The Memory lens's ramp as the engine draws it, freshest first (the engine's own stops: one hue, light to dark). */
const memoryRamp = (): string[] => (engine()?.MEMORY?.stops ?? []).map((c: number[]) => `rgb(${c.join(',')})`).reverse();

function initial(): boolean {
  let open = innerWidth >= 1300 && innerHeight >= 900;
  try {
    const v = localStorage.getItem(KEY);
    if (v === null) localStorage.setItem(KEY, 'closed');
    else open = v === 'open';
  } catch { /* storage off: the first-visit default */ }
  return open;
}

// brainmap.LEGEND, as the server sends it (lower case): worded here; any other line shows as sent
const LEGEND_EN = 'A colour separates the topics that touch, and the names tell them apart (eight colours serve every topic, so two far apart may share one); position = similar meaning (nearby points are related, distances are approximate); volume grows slower than the page count; counts are exact in text; bright fibres = your links; faint fibres = similar meaning; warm white fibres = bridges, the closest pages of two topics.';
const legendText = (s: string) => { const up = s.charAt(0).toUpperCase() + s.slice(1); return up === LEGEND_EN ? t('A colour separates the topics that touch, and the names tell them apart (eight colours serve every topic, so two far apart may share one); position = similar meaning (nearby points are related, distances are approximate); volume grows slower than the page count; counts are exact in text; bright fibres = your links; faint fibres = similar meaning; warm white fibres = bridges, the closest pages of two topics.') : up; };

export default function Legend() {
  const [open, setOpen] = useState(initial);
  const { home } = useStore(dash);
  const { mode, view, failed, hasStem } = useStore(bs);
  void hasStem;
  const m = home ? modelOf(home) : null;
  if (!m || !m.blob) return null;
  const three = view === '3d' && !failed, b = m.blob;
  const topics = b.lobes.filter((l) => l.count > 0 && !l.archive).sort((x, y) => y.count - x.count);
  const st = b.stem;
  const rows = (
    <>
      <ul className="lg-topics">
        {topics.slice(0, SHOWN).map((l) => (
          <li key={l.id}>
            <i className="ti-sw" aria-hidden="true" style={{ background: regionColor(m.home, l.id) ?? 'var(--color-ink-soft)' }} />
            <span className="nm">{l.title}</span>
            <span className="n tabular">{l.count.toLocaleString('en')}</span>
          </li>
        ))}
      </ul>
      {topics.length > SHOWN && <p>{tn(topics.length - SHOWN, '{n} more topic in the outline.', '{n} more topics in the outline.')}</p>}
    </>
  );
  return (
    <div className="brain-legend">
      <button type="button" className="chip" id="legend-toggle" aria-expanded={open} aria-controls="legend"
        onClick={() => { setOpen(!open); try { localStorage.setItem(KEY, open ? 'closed' : 'open'); } catch { /* not kept */ } }}>
        <ChevronRight className="lg-chev" size={14} strokeWidth={1.75} aria-hidden="true" />{t('Legend')}
      </button>
      <div id="legend" hidden={!open}>
        {b.legend && three && <p className="honest">{legendText(b.legend)}</p>}
        {three && mode === 'memory' ? (
          <>
            <ul className="lg-states">
              <li>
                <span>{t('Fresh')}</span>
                <span className="lg-ramp" aria-hidden="true">
                  {memoryRamp().map((c) => <span className="lg-chip" key={c}><i style={{ background: c }} /></span>)}
                </span>
                <span>{t('Fading')}</span>
              </li>
              <li>
                <span className="lg-chip" aria-hidden="true"><i className="ring" style={{ borderColor: STATE_INK.not_started }} /></span>
                <span>{t('No review yet')}</span>
              </li>
            </ul>
            <p>{MODE_LINES.memory}</p>
          </>
        ) : three && mode === 'mastery' ? (
          <>
            <ul className="lg-states">
              {STATES.map((s) => (
                <li key={s}>
                  <span className="lg-chip" aria-hidden="true"><i className={s === 'unverified' || s === 'not_started' ? 'ring' : ''} style={{ background: s === 'unverified' || s === 'not_started' ? 'transparent' : STATE_INK[s], borderColor: STATE_INK[s] }} /></span>
                  <State s={STATE_SHAPE[s]} word={stateWord(s)} />
                </li>
              ))}
            </ul>
            <p>{MODE_LINES.mastery}</p>
          </>
        ) : three && mode === 'growth' ? <><p>{MODE_LINES.growth}</p>{rows}</> : (
          <>
            {rows}
            {three ? <p>{MODE_LINES.activity}</p> : <><p>{t('Bigger means more linked. Brighter means changed lately.')}</p><p>{t('Use the outline or the list to reach each page by keyboard.')}</p></>}
          </>
        )}
        {!three && (
          <>
            <ul className="lg-vocab" aria-label={t('Shapes and borders on the map')}>
              {SHAPES.map(([k, shape]) => <li key={k}><i className={`lg-shape lg-${shape}`} aria-hidden="true" />{SHAPE_LINES[k] ?? SHAPE_LINES.concept}</li>)}
              <li><i className="lg-ring lg-solid" aria-hidden="true" />{t('Solid ring: touched in the last 7 days')}</li>
              <li><i className="lg-ring lg-dashed" aria-hidden="true" />{t('Dashed ring: replaced by a newer page')}</li>
              <li><i className="lg-ring lg-dotted" aria-hidden="true" />{t('Dotted ring: a review date within 14 days, or past')}</li>
            </ul>
          </>
        )}
        {three && <p className="lg-rays">{t('Solid rays: links. Faint rays: similar meaning.')}</p>}
        {three && ctl()?.legendNote && <p>{ctl().legendNote}</p>}
        {three && home?.ring && <p>{ringWords(home)}</p>}
        {three && st && st.shown > 0 && (
          <>
            <p>
              {(st.sites.some((x) => x[5])
                ? t('The stem below holds {sites} from your browsing: size by visits, brightness by the last visit, colour by category, a hollow ring when private.', { sites: tn(st.shown, '{n} website', '{n} websites') })
                : t('The stem below holds {sites} from your browsing: size by visits, brightness by the last visit, colour by category.', { sites: tn(st.shown, '{n} website', '{n} websites') }))
                + (st.total > st.shown ? ' ' + t('It shows the most visited and those of the last 30 days; the other {n} stay in the browsing store.', { n: st.total - st.shown }) : '')}
            </p>
            <ul className="lg-cats">
              {Object.keys(st.colors || {}).sort().filter((c) => /^#[0-9a-f]{6}$/i.test(String(st.colors![c]))).map((c) => (
                <li key={c}><i className="dot" aria-hidden="true" style={{ background: String(st.colors![c]) }} />{c.replace(/-/g, ' ')}</li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
