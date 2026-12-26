import { ChevronDown, ChevronUp } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useStore } from '../../store';
import { route } from '../route';
import { where } from '../../shell/nav';
import { Chip, Icon } from '../../kit';
import { langOf, t } from '../../i18n';
import type { BrainData } from './data';
import { MODE_LINES } from './model';
import { bk, pick, toggleLayer, type Layer, type View } from './store';

// The key to the stage: a pill that stands on the page's bottom line (the ask bar's and the sidebar's), and its matte tile opens above it, clear of the ask bar. While the tile is open the pill is gone and the
// tile's own first chip, "Key", folds it again (focus follows, so Tab does not start over). Its chips are switches: each one lights only that layer and dims the rest
// (the same layer as the "N due in all" chip in the top bar). The map has its coral dot and hollow ring; the 3D views add the websites, and say how to move.
// Beside them a folded list of the eight biggest clusters, each a button that picks it (the names are on the stage only as far as they fit).
const TOP = 8;
// The first visit shows the key opened, with the cluster colours, so the dots on the stage have their names beside them; after that the key starts folded to one chip.
const SEEN = 'keepfold.brain.legend';
const seenBefore = () => { try { return localStorage.getItem(SEEN) === '1'; } catch { return true; } };
const CHIPS: { id: Exclude<Layer, null>; word: () => string; key: string; three?: boolean }[] = [
  { id: 'recent', word: () => t('Kept in the last hour'), key: 'bk-key-coral' },
  { id: 'due', word: () => t('Due'), key: 'bk-key-ring' },
  { id: 'sites', word: () => t('Sites'), key: 'bk-key-site', three: true },
];

export default function Legend({ D, view }: { D: BrainData; view: View }) {
  const { layer, lens, sel, hide } = useStore(bk), three = view === 'brain' || view === 'galaxy', first = useState(() => !seenBefore())[0], [open, setOpen] = useState(first), [shown, setShown] = useState(first);
  const here = useStore(where).g === 'dash', onBrain = useStore(route).current === 'brain' && here; // the page is mounted while Home shows: the first visit is the first time it is on screen
  useEffect(() => { if (onBrain) try { localStorage.setItem(SEEN, '1'); } catch { /* storage blocked: it opens each time */ } }, [onBrain]);
  const top = D.L.clusters.filter((c) => !hide.includes(c.id)).sort((a, b) => b.n - a.n).slice(0, TOP); // a topic hidden for a shared screen is not named
  const box = useRef<HTMLDivElement>(null), body = useRef<HTMLDivElement>(null), moved = useRef(false);
  useEffect(() => { // the control that was pressed is hidden now: focus goes to its twin (not on the first render)
    if (moved.current) box.current?.querySelector<HTMLElement>('.bk-key-toggle:not([hidden])')?.focus();
    moved.current = true;
  }, [shown]);
  useEffect(() => { // the dock and the card above the key end where the key begins (the pill, or the opened tile): the stage learns how high that is above the key's own line
    const el = box.current, stage = el?.closest<HTMLElement>('.bk');
    if (!el || !stage) return;
    const tell = () => {
      const b = body.current, up = b && !b.hidden ? stage.getBoundingClientRect().bottom - b.getBoundingClientRect().top - (parseFloat(getComputedStyle(stage).getPropertyValue('--bk-leg-b')) || 0) : el.offsetHeight;
      stage.style.setProperty('--bk-leg-h', Math.max(el.offsetHeight, up) + 'px');
    };
    const ro = new ResizeObserver(tell);
    ro.observe(el);
    if (body.current) ro.observe(body.current);
    tell();
    return () => { ro.disconnect(); stage.style.removeProperty('--bk-leg-h'); };
  }, [shown, open]);
  return (
    <div ref={box} className="bk-legend k-tile" role="group" aria-label={t('Key')} data-folded={shown ? undefined : ''}>
      <Chip className="bk-key-toggle" aria-expanded={shown} aria-controls="bk-key-body" hidden={shown} onClick={() => setShown(true)}>{t('Key')}<Icon icon={ChevronUp} size={14} /></Chip>
      <div id="bk-key-body" ref={body} className="bk-key-body" hidden={!shown}>
        <Chip className="bk-key-toggle bk-key-head" aria-expanded aria-controls="bk-key-body" onClick={() => setShown(false)}>{t('Key')}<Icon icon={ChevronDown} size={14} /></Chip>
        {CHIPS.filter((c) => !c.three || three).map((c) => (
          <Chip key={c.id} className="bk-key" selected={layer === c.id} onClick={() => toggleLayer(c.id)}><b className={c.key} aria-hidden="true" />{c.word()}</Chip>
        ))}
        {top.length > 0 && (
          <Chip className="bk-fold" aria-expanded={open} aria-controls="bk-top-clusters" onClick={() => setOpen(!open)}>{t('Top clusters')}<Icon icon={open ? ChevronUp : ChevronDown} size={14} /></Chip>
        )}
        {open && (
          <ul id="bk-top-clusters" className="bk-top-clusters">
            {top.map((c) => (
              <li key={c.id}>
                <button type="button" className="bk-link" aria-pressed={sel?.id === c.id} onClick={() => pick({ kind: 'cluster', id: c.id })}>
                  <i className="bk-dot" aria-hidden="true" style={{ ['--dot' as string]: `var(--bk-c${c.slot})` }} /><span lang={langOf(c.title)}>{c.title}</span><em>{c.n}</em>
                </button>
              </li>
            ))}
          </ul>
        )}
        <span className="bk-key-note">{three && lens ? MODE_LINES.memory : view === 'map' ? t('Bigger star: more recalled') : view === 'galaxy' ? t('A cluster is a system, its memories orbit it. Websites ring the galaxy, an arc for each kind.') : t('Drag to turn, scroll to zoom, click to pick.')}</span>
      </div>
    </div>
  );
}
