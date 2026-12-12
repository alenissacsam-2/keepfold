import { useRef } from 'react';
import Button from './Button';
import { SavedMark, confirmDialog, toast, useSaved } from './feedback';
import { setRecall } from './eyes';

// Shown at #shell-story (no route, no key needed): one button for each piece of feedback, so the
// tests (and a person) can drive them. Phase 3's screens call the same functions.
export default function ShellStory() {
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
