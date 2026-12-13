import { Toggle } from '@base-ui/react/toggle';
import { ToggleGroup } from '@base-ui/react/toggle-group';
import { Toolbar } from '@base-ui/react/toolbar';
import { ChevronLeft, ChevronRight, Target } from 'lucide-react';
import { useReduced } from '../../hooks';
import { useStore } from '../../store';
import { dash } from '../store';
import { bs, hasStyle, setAlive, setArchive, setMode, setSpin, setSpread, setView, toggleStem, toggleToday, todayStep, type View } from './host';
import LookButton from './Look';
import { ringWords } from './model';

const VIEWS: [View, string][] = [['3d', '3D brain'], ['2d', '2D map'], ['list', 'List']];
const MODES: [string, string, string][] = [['activity', 'Activity', 'A'], ['mastery', 'Mastery', 'M'], ['growth', 'Growth', 'G']];

// One row at 1440 (a toolbar, with roving focus), wrapping to two under 1100. The 3D controls are
// absent in the 2D map and the List, which they would not act on.
export default function BrainToolbar() {
  const s = useStore(bs);
  const { home } = useStore(dash);
  const reduced = useReduced();
  const three = s.view === '3d' && !s.failed;
  const t = s.today;
  return (
    <Toolbar.Root className="brain-tools" id="brain-tools" aria-label="Brain controls">
      <ToggleGroup className="tb-group" aria-label="View" value={[s.view]} onValueChange={(v) => { if (v[0]) setView(v[0] as View); }}>
        {VIEWS.filter(([v]) => !s.failed || v !== '3d').map(([v, word]) => <Toolbar.Button key={v} render={<Toggle value={v} />} className="tb-btn" data-view={v}>{word}</Toolbar.Button>)}
      </ToggleGroup>
      {three && (
        <>
          <ToggleGroup className="tb-group" aria-label="Brain mode" value={[s.mode]} onValueChange={(v) => { if (v[0]) setMode(v[0]); }}>
            {MODES.map(([m, word, key]) => (
              <Toolbar.Button key={m} render={<Toggle value={m} />} className="tb-btn" data-mode={m} title={`${word} mode (${key} in the brain)`} aria-keyshortcuts={key}>{word}</Toolbar.Button>
            ))}
          </ToggleGroup>
          <span className="tb-group today-group">
            <Toolbar.Button render={<Toggle pressed={!!t} onPressedChange={toggleToday} />} className="tb-btn tbtn"
              title="Show everything from today in the brain: pages taught, tested, asked about, added or saved; the Left and Right arrow keys step through them; press again to leave Today">
              <Target size={16} strokeWidth={1.75} aria-hidden="true" />Today
            </Toolbar.Button>
            {t && t.n >= 2 && (
              <span className="today-step">
                <Toolbar.Button className="tb-btn tb-icon" aria-label="Previous" title="Previous page from today" onClick={() => todayStep(-1)}><ChevronLeft size={16} strokeWidth={1.75} aria-hidden="true" /></Toolbar.Button>
                <span className="today-at tabular">{t.at >= 0 ? `${t.at + 1} of ${t.n}` : `${t.n} today`}</span>
                <Toolbar.Button className="tb-btn tb-icon" aria-label="Next" title="Next page from today" onClick={() => todayStep(1)}><ChevronRight size={16} strokeWidth={1.75} aria-hidden="true" /></Toolbar.Button>
              </span>
            )}
          </span>
          <Toolbar.Button render={<Toggle pressed={s.spin && !reduced} onPressedChange={setSpin} />} className="tb-btn" aria-keyshortcuts="S" disabled={reduced} focusableWhenDisabled
            title={reduced ? 'Off while reduced motion is on' : 'Turn the brain slowly when idle (S in the brain)'}>Spin</Toolbar.Button>
          <Toolbar.Button render={<Toggle pressed={s.alive} onPressedChange={setAlive} />} className="tb-btn"
            title="Neurons fire now and then and waves drift through the topics; sleeps after 2 minutes idle">Alive</Toolbar.Button>
          {s.hasStem && (
            <Toolbar.Button render={<Toggle pressed={s.atStem} onPressedChange={toggleStem} />} className="tb-btn" title="Fly to the websites in the brain stem; press again for the whole brain">Websites</Toolbar.Button>
          )}
          <Toolbar.Button render={<Toggle pressed={s.archive} onPressedChange={setArchive} />} className="tb-btn"
            title={`Show the unsorted chats as a faint ring under the brain. ${home ? ringWords(home) : ''}`.trim()}>Unsorted chats</Toolbar.Button>
          {hasStyle() && <LookButton />}
          <label className="tb-spread" htmlFor="spread">
            Spread
            <input id="spread" type="range" min={0} max={100} step={5} value={s.spread} aria-label="Spread topics" aria-valuetext={`${s.spread}%`} onChange={(e) => setSpread(+e.target.value)} />
            <output htmlFor="spread" className="tabular">{s.spread}%</output>
          </label>
        </>
      )}
    </Toolbar.Root>
  );
}
