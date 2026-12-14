import { animate } from 'motion';
import { useRef } from 'react';
import Button from '../Button';
import { Card } from './card';
import { reduced } from '../hooks';
import { t } from '../i18n';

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
    <Card id="whats-new" className="news" boxRef={box} headRef title={t('What’s new in Keepfold {version}', { version: entries[0].version })}
      action={pending
        ? <Button variant="primary" onClick={async () => { if (await onGotIt()) await fold(); }}>{t('Got it')}</Button>
        : <Button variant="secondary" onClick={fold}>{t('Close')}</Button>}>
      {entries.map((e) => (
        <div className="pad" key={e.version}>
          {entries.length > 1 && <h3 className="news-v">{t('Keepfold {version}', { version: e.version })}</h3>}
          <ul data-user-content>{e.items.map((x, i) => <li key={i}>{x}</li>)}</ul>
          {e.do && e.do.length > 0 && (
            <>
              <p className="strong">{t('What to do')}</p>
              <ol data-user-content>{e.do.map((x, i) => <li key={i}>{x}</li>)}</ol>
            </>
          )}
        </div>
      ))}
    </Card>
  );
}
