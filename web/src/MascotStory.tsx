import { useEffect, useState } from 'react';
import Mascot, { type Force, type MascotState } from './Mascot';

const STATES: MascotState[] = ['idle', 'wake', 'saving', 'recall', 'sleep'];

// Shown at #mascot (#mascot-fast shortens the blink wait, for the tests). Every state, both crops, both themes;
// the big ones are buttons ("Say hi to Keepfold"), so a tap, a streak of taps and Enter can be tried by hand.
function States() {
  const fast = location.hash === '#mascot-fast';
  const blinkMs: [number, number] | undefined = fast ? [150, 250] : undefined;
  return (
    <>
      {(['light', 'dark'] as const).map((theme) => (
        <section key={theme} className="mk-panel" data-theme={theme}>
          {STATES.map((s) => (
            <div key={s} className="mk-cell">
              <Mascot state={s} blinkMs={blinkMs} pettable />
              <Mascot state={s} crop="eyes" blinkMs={blinkMs} />
              <span>{s}</span>
            </div>
          ))}
        </section>
      ))}
    </>
  );
}

// Shown at #mascot-shots: every state and every reaction held on show, light and dark, for the stills and the clip.
// Each cell forces what a real event would do (Mascot's `force`) and plays it again every few seconds, so a clip of
// the page shows the whole beat; #mascot-shots-still plays each once and leaves it be.
type Cell = { name: string; state: MascotState; crop?: 'full' | 'eyes'; force?: Force };
const CELLS: Cell[] = [
  { name: 'idle', state: 'idle' },
  { name: 'wake', state: 'wake' },
  { name: 'saving', state: 'saving' },
  { name: 'recall', state: 'recall' },
  { name: 'sleep', state: 'sleep' },
  { name: 'yawn', state: 'idle', force: { yawn: true } },
  { name: 'rest', state: 'idle', force: { rest: true } },
  { name: 'shift', state: 'idle', force: { micro: 'shift' } },
  { name: 'glance', state: 'idle', force: { micro: 'glance' } },
  { name: 'peek', state: 'idle', force: { micro: 'peek' } },
  { name: 'press', state: 'idle', force: { press: true } },
  { name: 'tap', state: 'idle', force: { react: 'hop' } },
  { name: 'flustered', state: 'idle', force: { react: 'flustered' } },
  { name: 'night tap', state: 'idle', force: { rest: true, react: 'stretch' } },
  { name: 'chomp', state: 'idle', force: { react: 'chomp' } },
  { name: 'hungry', state: 'idle', force: { hungry: true } },
  { name: 'listening', state: 'idle', force: { listen: true } },
  { name: 'eyes idle', state: 'idle', crop: 'eyes' },
  { name: 'eyes saving', state: 'saving', crop: 'eyes' },
  { name: 'eyes recall', state: 'recall', crop: 'eyes' },
  { name: 'eyes tap', state: 'idle', crop: 'eyes', force: { react: 'glad' } },
];
const LOOP_MS = 3600;

function Shot({ cell, round }: { cell: Cell; round: number }) {
  return (
    <div className="mk-cell" data-cell={cell.name}>
      <Mascot key={round} state={cell.state} crop={cell.crop ?? 'full'} size={cell.crop === 'eyes' ? 64 : 120} force={cell.force} />
      <span>{cell.name}</span>
    </div>
  );
}

function Shots() {
  const still = location.hash.endsWith('-still');
  const [round, setRound] = useState(0);
  useEffect(() => {
    if (still) return undefined;
    const id = window.setInterval(() => setRound((r) => r + 1), LOOP_MS);
    return () => clearInterval(id);
  }, [still]);
  return (
    <>
      {(['light', 'dark'] as const).map((theme) => (
        <section key={theme} className="mk-panel mk-shots" data-theme={theme}>
          {CELLS.map((c) => <Shot key={c.name} cell={c} round={round} />)}
        </section>
      ))}
    </>
  );
}

export default function MascotStory() {
  return <main className="mk-story">{location.hash.startsWith('#mascot-shots') ? <Shots /> : <States />}</main>;
}
