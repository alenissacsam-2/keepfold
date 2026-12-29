import { t } from './i18n';
import { Dialog } from '@base-ui/react/dialog';
import { useRef, useState } from 'react';
import DialogSheet from './DialogSheet';
import { HoldBtn, Row, State, Tile } from './kit';
import { Button, Choices, Panel, Pre, Steps } from './settings/ui';
import { SavedMark, confirmDialog, toast, useSaved } from './feedback';
import { setRecall, useEyes } from './eyes';
import Mascot from './Mascot';
import { SCREENS } from './screens';
import { loadSection } from './lifecycle';

// Shown at #shell-story (no route is chosen): the buttons for each kind of feedback, and test
// screens for Status and Chat that use the one section lifecycle, so the tests (and a person) can
// drive it. Phase 3's screens call the same functions.
function Feedback() {
  const target = useRef<HTMLSpanElement>(null);
  const [on, saved] = useSaved();
  return (
    <div className="story">
      <Button id="st-toast" onClick={() => toast(t('Saved.'))}>{t('Show a message')}</Button>
      <Button id="st-toast2" onClick={() => toast.ok(t('Copied to the clipboard.'))}>{t('Show a second message')}</Button>
      <Button id="st-error" onClick={() => toast.error(t('The notes folder is not writable. Pick another folder in Setup.'))}>{t('Show an error')}</Button>
      <Button id="st-action" onClick={() => toast(t('Moved 3 notes.'), { action: [t('Undo'), () => toast(t('Undone.'))] })}>{t('Show a message with Undo')}</Button>
      <Button id="st-save" onClick={() => saved(target.current)}>
        <span ref={target}>{t('Save')}</span>
      </Button>
      <SavedMark on={on} />
      <Button id="st-confirm" onClick={() => confirmDialog({ title: t('Apply these changes?'), ok: t('Apply'), run: () => toast(t('Applied.')), body: <p>{t('Keepfold will change these files.')}</p> })}>{t('Ask to confirm')}</Button>
      <HoldBtn id="st-hold" onHold={() => toast(t('Forgotten.'))} onOpen={() => confirmDialog({ title: t('Forget this chat?'), ok: t('Forget'), cancelFirst: true, run: () => toast(t('Forgotten.')), body: <p>{t('The chat is removed from your notes.')}</p> })}>{t('Hold to forget')}</HoldBtn>
      <Button id="st-busy" onClick={() => { document.body.dataset.busy = String(Number(document.body.dataset.busy ?? 0) + 1); return new Promise((r) => setTimeout(r, 700)); }}>{t('Do something slow')}</Button>
      <Button id="st-recall" onClick={() => setRecall(true)}>{t('Start a recall')}</Button>
      <Button id="st-recall-off" onClick={() => setRecall(false)}>{t('End the recall')}</Button>
    </div>
  );
}

// a matte card: the glass tests read what a card is not (no blur)
function Cards() {
  return (
    <div className="story" id="cards">
      <Tile id="st-card"><p>{t('Shortest paths, and when each algorithm applies.')}</p></Tile>
    </div>
  );
}

// the shared parts: the step bar, both chip roles, code text and a sheet with a long body (and a way to toast and confirm in it)
function Parts() {
  const [done, setDone] = useState(1);
  const [ed, setEd] = useState('student');
  const [picks, setPicks] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  return (
    <div className="story" id="parts">
      <Steps id="st-bar" name={t('Story progress')} done={done} total={5} label={t('{n} of 5 done', { n: done })} />
      <Button id="st-step" onClick={() => setDone((d) => Math.min(5, d + 1))}>{t('One more step')}</Button>
      <Choices id="st-ed" kind="one" label={t('Edition')} value={ed} onChange={setEd} options={[{ value: 'student', label: t('Keepfold Tutor') }, { value: 'personal', label: t('My own life and work') }, { value: 'business', label: t('My team or company') }]} />
      <Choices id="st-picks" kind="many" label={t('Picks')} value={picks} onToggle={(v, on) => setPicks((p) => (on ? [...p, v] : p.filter((x) => x !== v)))} options={[{ value: 'Exams', label: t('Exams') }, { value: 'Coding', label: t('Coding') }, { value: 'Writing', label: t('Writing') }]} />
      <Pre text={'uv tool run keepfold mcp --vault C:\\Users\\x\\Notes <img src=x onerror=alert(1)>'} />
      <Button id="st-sheet" onClick={() => setOpen(true)}>{t('Open a sheet')}</Button>
      <DialogSheet open={open} onClose={() => setOpen(false)} id="st-popup" title={t('A sheet')} wide initialFocus={() => document.getElementById('st-sheet-close')}
        footer={<Dialog.Close id="st-sheet-close" className="k-btn" data-variant="secondary" data-sm="">{t('Close')}</Dialog.Close>}>
        <div className="pad"><Button id="st-sheet-in">{t('A control in the body')}</Button> <Button id="st-sheet-toast" onClick={() => toast(t('Saved.'))}>{t('Show a message here')}</Button>{Array.from({ length: 40 }, (_, i) => <p key={i}>{t('Line {n} of a long body.', { n: i + 1 })}</p>)}</div>
      </DialogSheet>
    </div>
  );
}

// the answer of the stubbed route says `marker`; the screen is keyed by it, so a new answer redraws
// the whole body (as app.js's put() does) and focus has to find its way back
// the live eyes: the app has no mascot of its own, so the story page shows one to read what the page tells it (wake, saving, recall, sleep)
function Eyes() {
  return <div data-eyes=""><Mascot state={useEyes()} crop="eyes" size={32} /></div>;
}

function Screen({ id, data }: { id: 'status' | 'chat'; data: { marker?: string } }) {
  return (
    <div key={String(data.marker)}>
      <Eyes />
      {id === 'status' && <Feedback />}
      {id === 'status' && <Cards />}
      {id === 'status' && <Parts />}
      <Panel title={t('{id} panel', { id })} note={t('story')}>
        <Row label={t('Marker')} value={<span id="st-marker">{String(data.marker ?? t('none'))}</span>} detail={t('what the answer said')}
          actions={<Button id="st-refresh" onClick={() => loadSection(id)}>{t('Refresh')}</Button>} />
        {(['ok', 'warn', 'off', 'bad'] as const).map((k) => <Row key={k} label={t('State')} value={<State s={k} />} />)}
      </Panel>
    </div>
  );
}

if (location.hash === '#shell-story') {
  SCREENS.status = (d) => <Screen id="status" data={d} />;
  SCREENS.chat = (d) => <Screen id="chat" data={d} />;
}

