import { useRef } from 'react';
import { Board, Row, State } from './Board';
import Button from './Button';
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

// the answer of the stubbed route says `marker`; the screen is keyed by it, so a new answer redraws
// the whole body (as app.js's put() does) and focus has to find its way back
function Screen({ id, data }: { id: 'status' | 'chat'; data: { marker?: string } }) {
  return (
    <div key={String(data.marker)}>
      {id === 'status' && <Feedback />}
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

