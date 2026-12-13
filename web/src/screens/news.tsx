import { animate } from 'motion';
import { useRef } from 'react';
import Button from '../Button';
import { Card } from './card';
import { reduced } from '../hooks';

export type News = { version: string; items: string[]; do?: string[] };

/* What's new in Keepfold X: the one memorable moment on Status. A sheet with its top-right corner
   folded down (shell.css .news). Got it (`pending`, after an update) or Close folds it up along its top
   edge (220 ms); reduced motion removes it at once. `gone` then moves focus to the h1. Lines are text. */
export default function WhatsNew({ entries, pending, onGotIt, gone }: {
  entries: News[]; pending: boolean; onGotIt: () => Promise<boolean>; gone: () => void;
}) {
  const box = useRef<HTMLElement>(null);
  const fold = async () => {
    const el = box.current;
    if (el && !reduced()) await animate(el, { scaleY: [1, 0] }, { duration: 0.22, ease: [0.22, 1, 0.36, 1] });
    gone();
  };
  return (
    <Card id="whats-new" className="news" boxRef={box} headRef title={`What’s new in Keepfold ${entries[0].version}`}
      action={pending
        ? <Button variant="primary" onClick={async () => { if (await onGotIt()) await fold(); }}>Got it</Button>
        : <Button variant="secondary" onClick={fold}>Close</Button>}>
      {entries.map((e) => (
        <div className="pad" key={e.version}>
          {entries.length > 1 && <h3 className="news-v">{`Keepfold ${e.version}`}</h3>}
          <ul>{e.items.map((t, i) => <li key={i}>{t}</li>)}</ul>
          {e.do && e.do.length > 0 && (
            <>
              <p className="strong">What to do</p>
              <ol>{e.do.map((t, i) => <li key={i}>{t}</li>)}</ol>
            </>
          )}
        </div>
      ))}
    </Card>
  );
}
