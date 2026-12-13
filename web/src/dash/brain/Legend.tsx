import { ChevronRight } from 'lucide-react';
import { useState } from 'react';
import { State } from '../../Board';
import { STATE_SHAPE, plural, regionColor } from '../home/model';
import { useStore } from '../../store';
import { dash } from '../store';
import { bs, ctl } from './host';
import { MODE_LINES, SHAPES, modelOf, ringWords, STATES, stateWord } from './model';

// Under the stage: the legend. Activity (and the 2D map and the List): one row per topic with its swatch, its name and its
// page count; Mastery: the five states, each a glyph, a word and a swatch; Growth: today's growth text. A swatch only
// separates neighbours: the name is always beside it, and the outline lists every topic. First visit it opens only on a
// window of at least 1300 x 900, then it remembers `keepfold.legend`.
const KEY = 'keepfold.legend';
const SHOWN = 16;
// the states by lightness on the stage (S-8); the two without a mastery are drawn as a hollow ring in the brain's neutral
const STATE_INK: Record<string, string> = { solid: '#f6f2ea', learning: '#b9b1a1', needs_refresh: '#8f8676', unverified: '#8b93a1', not_started: '#8b93a1' };

function initial(): boolean {
  let open = innerWidth >= 1300 && innerHeight >= 900;
  try {
    const v = localStorage.getItem(KEY);
    if (v === null) localStorage.setItem(KEY, 'closed');
    else open = v === 'open';
  } catch { /* storage off: the first-visit default */ }
  return open;
}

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
      {topics.length > SHOWN && <p>{`${plural(topics.length - SHOWN, 'more topic')} in the outline.`}</p>}
    </>
  );
  return (
    <div className="brain-legend">
      <button type="button" className="chip" id="legend-toggle" aria-expanded={open} aria-controls="legend"
        onClick={() => { setOpen(!open); try { localStorage.setItem(KEY, open ? 'closed' : 'open'); } catch { /* not kept */ } }}>
        <ChevronRight className="lg-chev" size={14} strokeWidth={1.75} aria-hidden="true" />Legend
      </button>
      <div id="legend" hidden={!open}>
        {b.legend && three && <p className="honest">{b.legend.charAt(0).toUpperCase() + b.legend.slice(1)}</p>}
        {three && mode === 'mastery' ? (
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
            {three ? <p>{MODE_LINES.activity}</p> : <><p>Bigger means more linked. Brighter means changed lately.</p><p>Use the outline or the list to reach each page by keyboard.</p></>}
          </>
        )}
        {!three && (
          <>
            <ul className="lg-vocab" aria-label="Shapes and borders on the map">
              {SHAPES.map(([k, shape]) => <li key={k}><i className={`lg-shape lg-${shape}`} aria-hidden="true" />{`${shape[0].toUpperCase()}${shape.slice(1)}: ${k === 'chat' ? 'a saved chat' : k === 'decision' ? 'a decision' : k === 'project' ? 'a project' : k === 'note' ? 'a note' : 'a concept'}`}</li>)}
              <li><i className="lg-ring lg-solid" aria-hidden="true" />Solid ring: touched in the last 7 days</li>
              <li><i className="lg-ring lg-dashed" aria-hidden="true" />Dashed ring: replaced by a newer page</li>
              <li><i className="lg-ring lg-dotted" aria-hidden="true" />Dotted ring: a review date within 14 days, or past</li>
            </ul>
          </>
        )}
        {three && ctl()?.legendNote && <p>{ctl().legendNote}</p>}
        {three && home?.ring && <p>{ringWords(home)}</p>}
        {three && st && st.shown > 0 && (
          <>
            <p>
              {`The stem below holds ${plural(st.shown, 'website')} from your browsing: size by visits, brightness by the last visit, colour by category`
                + (st.sites.some((x) => x[5]) ? ', a hollow ring when private' : '') + '.'
                + (st.total > st.shown ? ` It shows the most visited and those of the last 30 days; the other ${st.total - st.shown} stay in the browsing store.` : '')}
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
