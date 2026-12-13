import { Dialog } from '@base-ui/react/dialog';
import { useRef, useState } from 'react';
import { Board, Row, State } from './Board';
import Button from './Button';
import Chips from './Chips';
import DateLabel from './DateLabel';
import DialogSheet from './DialogSheet';
import DrawerFront from './DrawerFront';
import IndexCard from './IndexCard';
import NewTodayDot from './NewTodayDot';
import Pre from './Pre';
import Slip from './Slip';
import StepBar from './StepBar';
import { SavedMark, confirmDialog, toast, useSaved } from './feedback';
import { setRecall } from './eyes';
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
      <Button id="st-toast" onClick={() => toast('Saved.')}>Show a message</Button>
      <Button id="st-toast2" onClick={() => toast.ok('Copied to the clipboard.')}>Show a second message</Button>
      <Button id="st-error" onClick={() => toast.error('The notes folder is not writable. Pick another folder in Setup.')}>Show an error</Button>
      <Button id="st-action" onClick={() => toast('Moved 3 notes.', { action: ['Undo', () => toast('Undone.')] })}>Show a message with Undo</Button>
      <Button id="st-save" onClick={() => saved(target.current)}>
        <span ref={target}>Save</span>
      </Button>
      <SavedMark on={on} />
      <Button id="st-confirm" onClick={() => confirmDialog({ title: 'Apply these changes?', ok: 'Apply', run: () => toast('Applied.'), body: <p>Keepfold will change these files.</p> })}>Ask to confirm</Button>
      <Button id="st-hold" onClick={() => confirmDialog({ title: 'Forget this chat?', ok: 'Forget', hold: true, run: () => toast('Forgotten.'), body: <p>The chat is removed from your notes.</p> })}>Ask to confirm and hold</Button>
      <Button id="st-busy" onClick={() => { document.body.dataset.busy = String(Number(document.body.dataset.busy ?? 0) + 1); return new Promise((r) => setTimeout(r, 700)); }}>Do something slow</Button>
      <Button id="st-recall" onClick={() => setRecall(true)}>Start a recall</Button>
      <Button id="st-recall-off" onClick={() => setRecall(false)}>End the recall</Button>
    </div>
  );
}

// the paper primitives (R2): an index card, a slip, a date label, the new-today line and a drawer front
function Paper() {
  const day = (d: string) => <DateLabel ts={`2026-12-${d}T09:00:00`} words={`${Number(d)} Dec`} />;
  return (
    <div className="story story-paper" id="paper">
      <IndexCard id="st-icard" head="Graph algorithms" callNo="QA76.9 .G7"><p>Shortest paths, and when each algorithm applies.</p></IndexCard>
      <Slip id="st-slip" title="Due today" rows={[
        { id: 'a', title: 'Graph algorithms', callNo: 'QA76.9 .G7', date: day('12') },
        { id: 'b', title: 'Organic chemistry: SN1 vs SN2', callNo: 'QD281 .S5', date: day('13') },
      ]} />
      <NewTodayDot>4 cards from Claude arrived today</NewTodayDot>
      <DrawerFront as="div" label="Needs you" count={2} />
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
      <StepBar id="st-bar" name="Story progress" done={done} total={5} label={`${done} of 5 done`} />
      <Button id="st-step" onClick={() => setDone((d) => Math.min(5, d + 1))}>One more step</Button>
      <Chips id="st-ed" kind="one" label="Edition" value={ed} onChange={setEd} options={[{ value: 'student', label: 'Studying' }, { value: 'personal', label: 'My own life and work' }, { value: 'business', label: 'My team or company' }]} />
      <Chips id="st-picks" kind="many" label="Picks" value={picks} onToggle={(v, on) => setPicks((p) => (on ? [...p, v] : p.filter((x) => x !== v)))} options={['Exams', 'Coding', 'Writing'].map((x) => ({ value: x, label: x }))} />
      <Pre text={'uv tool run keepfold mcp --vault C:\\Users\\x\\Notes <img src=x onerror=alert(1)>'} />
      <Button id="st-sheet" onClick={() => setOpen(true)}>Open a sheet</Button>
      <DialogSheet open={open} onClose={() => setOpen(false)} id="st-popup" title="A sheet" wide initialFocus={() => document.getElementById('st-sheet-close')}
        footer={<Dialog.Close id="st-sheet-close" className="btn btn-secondary">Close</Dialog.Close>}>
        <div className="pad"><Button id="st-sheet-in">A control in the body</Button> <Button id="st-sheet-toast" onClick={() => toast('Saved.')}>Show a message here</Button>{Array.from({ length: 40 }, (_, i) => <p key={i}>{`Line ${i + 1} of a long body.`}</p>)}</div>
      </DialogSheet>
    </div>
  );
}

// the answer of the stubbed route says `marker`; the screen is keyed by it, so a new answer redraws
// the whole body (as app.js's put() does) and focus has to find its way back
function Screen({ id, data }: { id: 'status' | 'chat'; data: { marker?: string } }) {
  return (
    <div key={String(data.marker)}>
      {id === 'status' && <Feedback />}
      {id === 'status' && <Paper />}
      {id === 'status' && <Parts />}
      <Board title={`${id} board`} note="story">
        <Row title="Marker" value={<span id="st-marker">{String(data.marker ?? 'none')}</span>} sub="what the answer said"
          actions={<Button id="st-refresh" onClick={() => loadSection(id)}>Refresh</Button>} />
        <Row title="State" value={<State s="ok" />} />
        <Row title="State" value={<State s="warn" />} />
        <Row title="State" value={<State s="off" />} />
        <Row title="State" value={<State s="bad" />} />
      </Board>
    </div>
  );
}

if (location.hash === '#shell-story') {
  SCREENS.status = (d) => <Screen id="status" data={d} />;
  SCREENS.chat = (d) => <Screen id="chat" data={d} />;
}

