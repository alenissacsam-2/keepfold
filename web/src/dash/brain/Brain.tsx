import { Search } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import Button from '../../Button';
import Chips from '../../Chips';
import { State } from '../../Board';
import { useMedia } from '../../hooks';
import { useStore } from '../../store';
import { t } from '../../i18n';
import { STATE_SHAPE } from '../home/model';
import { LIVE } from '../mode';
import { dash } from '../store';
import { bf, bs, engine, savePicture, say, setFind, toggleKind, toggleState } from './host';
import Growth from './Growth';
import Inspector from './Inspector';
import Legend from './Legend';
import List from './List';
import Map2D from './Map2D';
import { KGROUPS, modelOf, STATES, stateWord } from './model';
import Outline from './Outline';
import Rails from './RailsView';
import BrainSlot, { NoBrain } from './Slot';
import BrainToolbar from './Toolbar';

// The Brain tab (S-8): a toolbar, the stage (the 3D brain, the 2D map or the List), the legend and Save picture
// under it, and the Filters rail. The inspector is a sheet over the stage's right edge. The render loop of the
// 3D brain is the engine's, in the one host that BrainSlot places; nothing here draws a frame of it.
function Rail() {
  const narrow = useMedia('(max-width: 1099.98px)');
  const [open, setOpen] = useState(!narrow);
  useEffect(() => setOpen(!narrow), [narrow]);
  const f = useStore(bf);
  const [text, setText] = useState('');
  const [note, setNote] = useState('');
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  // a Clear search elsewhere (the List) empties the box here too
  useEffect(() => { if (!f.q) { setText(''); setNote(''); } }, [f.q]);
  return (
    <aside className="brain-rail" id="rail" aria-label={t('Filters')}>
      <button type="button" className="chip" id="rail-toggle" aria-expanded={open} aria-controls="rail-body" onClick={() => setOpen(!open)}>{t('Filters')}</button>
      <div id="rail-body" hidden={!open}>
        <label className="rail-label" htmlFor="bq">{t('Find in the brain')}</label>
        <div className="rail-find">
          <Search size={16} strokeWidth={1.75} aria-hidden="true" />
          <input id="bq" type="search" autoComplete="off" value={text}
            onChange={(e) => {
              const v = e.target.value;
              setText(v);
              clearTimeout(timer.current);
              timer.current = window.setTimeout(() => { const msg = setFind(v); setNote(msg); if (msg) say(msg); }, 160);
            }} />
        </div>
        <p className="rail-note" id="bq-note">{note}</p>
        <h2 className="rail-h">{t('Kinds')}</h2>
        <Chips id="bkinds" kind="many" label={t('Kinds')} value={KGROUPS.map(([k]) => k).filter((k) => f.kinds.has(k))}
          options={KGROUPS.map(([value, label]) => ({ value, label }))} onToggle={(k) => toggleKind(k)} />
        <h2 className="rail-h">{t('Concept states')}</h2>
        <Chips id="bstates" kind="many" label={t('Concept states')} value={STATES.filter((s) => f.states.has(s))}
          options={STATES.map((s) => ({ value: s, label: <State s={STATE_SHAPE[s]} word={stateWord(s)} /> }))} onToggle={(s) => toggleState(s)} />
        <Rails />
        <h2 className="rail-h">{t('Outline')}</h2>
        <Outline />
      </div>
    </aside>
  );
}

export default function Brain() {
  const { view, failed, live } = useStore(bs);
  const { home } = useStore(dash);
  useEffect(() => {
    // no 3D (no blob, no engine): the tab starts on the 2D map and the 3D option is gone
    if (home && !failed && (!modelOf(home).blob || !engine())) bs.set({ failed: true, view: bs.get().view === '3d' ? '2d' : bs.get().view });
  }, [home, failed]);
  if (!home) return null;
  return (
    <div className="brain-tab" id="brain-tab">
      <BrainToolbar />
      <Growth />
      <div className="brain-body">
        <div className="brain-main">
          <div className="brain-stagewrap">
            <div hidden={view !== '3d' || failed}><BrainSlot where="brain" /></div>
            {view !== '3d' && failed && <NoBrain />}
            {view === '2d' && <Map2D />}
            {view === 'list' && <List />}
            <Inspector />
          </div>
          <div className="brain-under">
            <Legend />
            {LIVE && view === '3d' && !failed && (
              <div className="brain-save">
                <Button variant="secondary" onClick={savePicture}>{t('Save picture')}</Button>
                <span className="brain-save-note">{t('Drawn on this computer.')}</span>
              </div>
            )}
          </div>
        </div>
        <Rail />
      </div>
      <div id="brain-live" className="visually-hidden" role="status" aria-live="polite">{live}</div>
    </div>
  );
}
