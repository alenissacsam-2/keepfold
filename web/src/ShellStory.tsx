import { t } from './i18n';
import { Dialog } from '@base-ui/react/dialog';
import { useRef, useState } from 'react';
import { Board, Row, State } from './Board';
import Button from './Button';
import Chips from './Chips';
import DateLabel from './DateLabel';
import DialogSheet from './DialogSheet';
import IndexCard from './IndexCard';
import NewTodayDot from './NewTodayDot';
import Pre from './Pre';
import Slip from './Slip';
import StepBar from './StepBar';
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
    <div className="sheet story">
      <Button id="st-toast" onClick={() => toast(t('Saved.'))}>{t('Show a message')}</Button>
      <Button id="st-toast2" onClick={() => toast.ok(t('Copied to the clipboard.'))}>{t('Show a second message')}</Button>
      <Button id="st-error" onClick={() => toast.error(t('The notes folder is not writable. Pick another folder in Setup.'))}>{t('Show an error')}</Button>
      <Button id="st-action" onClick={() => toast(t('Moved 3 notes.'), { action: [t('Undo'), () => toast(t('Undone.'))] })}>{t('Show a message with Undo')}</Button>
      <Button id="st-save" onClick={() => saved(target.current)}>
        <span ref={target}>{t('Save')}</span>
      </Button>
      <SavedMark on={on} />
      <Button id="st-confirm" onClick={() => confirmDialog({ title: t('Apply these changes?'), ok: t('Apply'), run: () => toast(t('Applied.')), body: <p>{t('Keepfold will change these files.')}</p> })}>{t('Ask to confirm')}</Button>
      <Button id="st-hold" onClick={() => confirmDialog({ title: t('Forget this chat?'), ok: t('Forget'), hold: true, run: () => toast(t('Forgotten.')), body: <p>{t('The chat is removed from your notes.')}</p> })}>{t('Ask to confirm and hold')}</Button>
      <Button id="st-busy" onClick={() => { document.body.dataset.busy = String(Number(document.body.dataset.busy ?? 0) + 1); return new Promise((r) => setTimeout(r, 700)); }}>{t('Do something slow')}</Button>
      <Button id="st-recall" onClick={() => setRecall(true)}>{t('Start a recall')}</Button>
      <Button id="st-recall-off" onClick={() => setRecall(false)}>{t('End the recall')}</Button>
    </div>
  );
}

// the paper primitives (R2): an index card, a slip, a date label and the new-today line
function Paper() {
  const day = (d: string) => <DateLabel ts={`2026-12-${d}T09:00:00`} words={t('{n} Dec', { n: Number(d) })} />;
  return (
    <div className="story story-paper" id="paper">
      <IndexCard id="st-icard" head="Graph algorithms" callNo="QA76.9 .G7"><p>{t('Shortest paths, and when each algorithm applies.')}</p></IndexCard>
      <Slip id="st-slip" title={t('Due today')} rows={[
        { id: 'a', title: 'Graph algorithms', callNo: 'QA76.9 .G7', date: day('12') },
        { id: 'b', title: 'Organic chemistry: SN1 vs SN2', callNo: 'QD281 .S5', date: day('13') },
      ]} />
      <NewTodayDot>{t('4 cards from Claude arrived today')}</NewTodayDot>
    </div>
  );
}

// wave 3c's shared parts: the step bar, both chip roles, code text and a sheet with a long body (and a way to toast and confirm in it)
function Parts() {
  const [done, setDone] = useState(1);
  const [ed, setEd] = useState('student');
  const [picks, setPicks] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  return (
    <div className="sheet story" id="parts">
      <StepBar id="st-bar" name={t('Story progress')} done={done} total={5} label={t('{n} of 5 done', { n: done })} />
      <Button id="st-step" onClick={() => setDone((d) => Math.min(5, d + 1))}>{t('One more step')}</Button>
      <Chips id="st-ed" kind="one" label={t('Edition')} value={ed} onChange={setEd} options={[{ value: 'student', label: t('Studying') }, { value: 'personal', label: t('My own life and work') }, { value: 'business', label: t('My team or company') }]} />
      <Chips id="st-picks" kind="many" label={t('Picks')} value={picks} onToggle={(v, on) => setPicks((p) => (on ? [...p, v] : p.filter((x) => x !== v)))} options={[{ value: 'Exams', label: t('Exams') }, { value: 'Coding', label: t('Coding') }, { value: 'Writing', label: t('Writing') }]} />
      <Pre text={'uv tool run keepfold mcp --vault C:\\Users\\x\\Notes <img src=x onerror=alert(1)>'} />
      <Button id="st-sheet" onClick={() => setOpen(true)}>{t('Open a sheet')}</Button>
      <DialogSheet open={open} onClose={() => setOpen(false)} id="st-popup" title={t('A sheet')} wide initialFocus={() => document.getElementById('st-sheet-close')}
        footer={<Dialog.Close id="st-sheet-close" className="btn btn-secondary">{t('Close')}</Dialog.Close>}>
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
      {id === 'status' && <Paper />}
      {id === 'status' && <Parts />}
      <Board title={t('{id} board', { id })} note={t('story')}>
        <Row title={t('Marker')} value={<span id="st-marker">{String(data.marker ?? t('none'))}</span>} sub={t('what the answer said')}
          actions={<Button id="st-refresh" onClick={() => loadSection(id)}>{t('Refresh')}</Button>} />
        <Row title={t('State')} value={<State s="ok" />} />
        <Row title={t('State')} value={<State s="warn" />} />
        <Row title={t('State')} value={<State s="off" />} />
        <Row title={t('State')} value={<State s="bad" />} />
      </Board>
    </div>
  );
}

if (location.hash === '#shell-story') {
  SCREENS.status = (d) => <Screen id="status" data={d} />;
  SCREENS.chat = (d) => <Screen id="chat" data={d} />;
}

