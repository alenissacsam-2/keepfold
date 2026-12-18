import { Toggle } from '@base-ui/react/toggle';
import { ToggleGroup } from '@base-ui/react/toggle-group';
import { Toolbar } from '@base-ui/react/toolbar';
import { ChevronLeft, ChevronRight, Maximize2, Target } from 'lucide-react';
import { useState } from 'react';
import { useReduced } from '../../hooks';
import { t } from '../../i18n';
import { useStore } from '../../store';
import { dash } from '../store';
import { bs, choiceOf, chooseView, choices, hasStyle, setAlive, setArchive, setFull, setMode, setSpin, setSpread, toggleStem, toggleToday, todayStep, type Choice } from './host';
import { FULL_KEY } from './keys';
import LookButton from './Look';
import { ringWords } from './model';

const MODES: [string, string, string][] = [['activity', t('Activity'), 'A'], ['mastery', t('Mastery'), 'M'], ['growth', t('Growth'), 'G'], ['memory', t('Memory'), 'R']];

// One row at 1440 (a toolbar, with roving focus), wrapping to two under 1100; on a phone two rows that scroll sideways (the
// views, then the rest), with Look and Spread behind More. The 3D controls are
// absent in the 2D map and the List, which they would not act on; the topic spread and the websites
// belong to the brain's shape and are absent in the galaxy.
export default function BrainToolbar() {
  const s = useStore(bs);
  const { home } = useStore(dash);
  const reduced = useReduced();
  const three = s.view === '3d' && !s.failed, brainShape = three && s.engineView === 'brain';
  const td = s.today;
  const [more, setMore] = useState(false); // phone: Look and Spread are behind More
  return (
    <Toolbar.Root className="brain-tools" id="brain-tools" aria-label={t('Brain controls')}>
      <ToggleGroup className="tb-group tb-views" aria-label={t('View')} value={[choiceOf(s)]} onValueChange={(v) => { if (v[0]) chooseView(v[0] as Choice); }}>
        {choices(s).map(([v, word]) => <Toolbar.Button key={v} render={<Toggle value={v} />} className="tb-btn" data-view={v}>{word}</Toolbar.Button>)}
      </ToggleGroup>
      {three && (
        <>
          <div className="tb-rest">
          <ToggleGroup className="tb-group" aria-label={t('Brain mode')} value={[s.mode]} onValueChange={(v) => { if (v[0]) setMode(v[0]); }}>
            {MODES.map(([m, word, key]) => (
              <Toolbar.Button key={m} render={<Toggle value={m} />} className="tb-btn" data-mode={m} title={t('{mode} mode ({key} in the brain)', { mode: word, key })} aria-keyshortcuts={key}>{word}</Toolbar.Button>
            ))}
          </ToggleGroup>
          <span className="tb-group today-group">
            <Toolbar.Button render={<Toggle pressed={!!td} onPressedChange={toggleToday} />} className="tb-btn tbtn"
              title={t('Show everything from today in the brain: pages taught, tested, asked about, added or saved; the Left and Right arrow keys step through them; press again to leave Today')}>
              <Target size={16} strokeWidth={1.75} aria-hidden="true" />{t('Today')}
            </Toolbar.Button>
            {td && td.n >= 2 && (
              <span className="today-step">
                <Toolbar.Button className="tb-btn tb-icon" aria-label={t('Previous')} title={t('Previous page from today')} onClick={() => todayStep(-1)}><ChevronLeft size={16} strokeWidth={1.75} aria-hidden="true" /></Toolbar.Button>
                <span className="today-at tabular">{td.at >= 0 ? t('{at} of {n}', { at: td.at + 1, n: td.n }) : t('{n} today', { n: td.n })}</span>
                <Toolbar.Button className="tb-btn tb-icon" aria-label={t('Next')} title={t('Next page from today')} onClick={() => todayStep(1)}><ChevronRight size={16} strokeWidth={1.75} aria-hidden="true" /></Toolbar.Button>
              </span>
            )}
          </span>
          <Toolbar.Button render={<Toggle pressed={s.spin && !reduced} onPressedChange={setSpin} />} className="tb-btn" aria-keyshortcuts="S" disabled={reduced} focusableWhenDisabled
            title={reduced ? t('Off while reduced motion is on') : t('Turn the brain slowly when idle (S in the brain)')}>{t('Spin')}</Toolbar.Button>
          <Toolbar.Button render={<Toggle pressed={s.alive} onPressedChange={setAlive} />} className="tb-btn"
            title={t('Neurons fire now and then and waves drift through the topics; sleeps after 2 minutes idle')}>{t('Alive')}</Toolbar.Button>
          {brainShape && s.hasStem && (
            <Toolbar.Button render={<Toggle pressed={s.atStem} onPressedChange={toggleStem} />} className="tb-btn" title={t('Fly to the websites in the brain stem; press again for the whole brain')}>{t('Websites')}</Toolbar.Button>
          )}
          <Toolbar.Button render={<Toggle pressed={s.archive} onPressedChange={setArchive} />} className="tb-btn"
            title={`${t('Show the unsorted chats as a faint ring under the brain.')} ${home ? ringWords(home) : ''}`.trim()}>{t('Unsorted chats')}</Toolbar.Button>
          <Toolbar.Button render={<Toggle pressed={s.full} onPressedChange={(on) => setFull(on)} />} className="tb-btn tb-full" id="brain-full" aria-keyshortcuts={FULL_KEY}
            title={t('Fill the window with the stage ({key} in the Brain tab)', { key: FULL_KEY })}><Maximize2 size={16} strokeWidth={1.75} aria-hidden="true" /><span className="tb-word">{t('Full view')}</span></Toolbar.Button>
          <Toolbar.Button className="tb-btn tb-more" aria-expanded={more} aria-controls="tb-extra" onClick={() => setMore(!more)}>{t('More')}</Toolbar.Button>
          </div>
          <div className="tb-extra" id="tb-extra" data-open={more ? '' : undefined}>
          {hasStyle() && <LookButton />}
          {brainShape && (
            <label className="tb-spread" htmlFor="spread">
              {t('Spread')}
              <input id="spread" type="range" min={0} max={100} step={5} value={s.spread} aria-label={t('Spread topics')} aria-valuetext={`${s.spread}%`} onChange={(e) => setSpread(+e.target.value)} />
              <output htmlFor="spread" className="tabular">{s.spread}%</output>
            </label>
          )}
          </div>
        </>
      )}
    </Toolbar.Root>
  );
}
