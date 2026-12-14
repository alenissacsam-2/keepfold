import { useCallback, useEffect, useRef, useState } from 'react';
import { Board } from '../../Board';
import Button from '../../Button';
import { reduced } from '../../hooks';
import { t } from '../../i18n';
import { dapi } from '../api';
import { useLayer } from '../layers';

/* eslint-disable @typescript-eslint/no-explicit-any */
/* The 90-second check: up to 3 due concepts, recall, reveal, self-grade, a text countdown. The answer
   time is shown here only: never sent, never stored. */
const COLD_S = 90;
const ANSWERS: [string, string][] = [['forgot', t('Forgot')], ['shaky', t('Shaky')], ['knew', t('Knew it')]];
const clock = (s: number) => t('{time} left', { time: `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}` });

function Item({ it, over, onDone }: { it: any; over: boolean; onDone: () => void }) {
  const [shown, setShown] = useState(false);
  const [said, setSaid] = useState('');
  const [done, setDone] = useState(false);
  const at = useRef(0), acts = useRef<HTMLDivElement>(null);
  useEffect(() => { if (shown) acts.current?.querySelector('button')?.focus(); }, [shown]);
  return (
    <div className="cold-item">
      <h3>{it.title}</h3>
      <p>{t('Recall what you know, then reveal.')}</p>
      {!shown && <Button aria-label={t('Reveal what you wrote about {title}', { title: it.title })} onClick={() => { at.current = performance.now(); setShown(true); }}>{t('Reveal')}</Button>}
      {shown && <p className="cold-sum">{it.summary || t('Its page has no summary yet.')}</p>}
      {shown && (
        <div className="cold-acts" ref={acts}>
          {ANSWERS.map(([k, word]) => (
            <Button key={k} aria-label={t('{answer}: {title}', { answer: word, title: it.title })} aria-disabled={done || over || undefined}
              onClick={async () => {
                if (done || over) return;
                setDone(true);
                const secs = Math.round((performance.now() - at.current) / 1000), took = t('answered in {n} s', { n: String(secs) });
                try {
                  await dapi('/api/home/check/answer', { id: it.id, answer: k });
                  setSaid(t('Saved: {answer}, {took}.', { answer: word, took }));
                } catch (e) { setSaid(t('Not saved, {took}. {error}', { took, error: (e as Error).message })); }
                onDone();
              }}>{word}</Button>
          ))}
        </div>
      )}
      <p className="muted" aria-live="polite">{said}</p>
    </div>
  );
}

export default function ColdCheck({ onClose }: { onClose: () => void }) {
  const [phase, setPhase] = useState<'loading' | 'error' | 'empty' | 'run'>('loading');
  const [items, setItems] = useState<any[]>([]);
  const [fail, setFail] = useState('');
  const [left, setLeft] = useState(COLD_S);
  const [nolimit, setNolimit] = useState(() => reduced()); // on by default for anyone who asked for less motion
  const [end, setEnd] = useState<string | null>(null);
  const answered = useRef(0), box = useRef<HTMLDivElement>(null);
  useLayer(true, onClose);
  useEffect(() => {
    let dead = false;
    dapi('/api/home/check').then((r) => {
      if (dead) return;
      const list = r.items || [];
      setItems(list);
      setPhase(list.length ? 'run' : 'empty');
    }, (e: Error) => { if (!dead) { setFail(t('The check could not load. {error}', { error: e.message })); setPhase('error'); } });
    return () => { dead = true; };
  }, []);
  // the first Reveal gets the focus once the items are in; an empty or failed check puts it on Close
  useEffect(() => {
    if (phase === 'run') box.current?.querySelector<HTMLElement>('.cold-item button')?.focus();
    else if (phase !== 'loading') box.current?.querySelector<HTMLElement>('.cold-close')?.focus();
  }, [phase]);
  useEffect(() => {
    if (phase !== 'run' || nolimit || end) return;
    const tick = setInterval(() => setLeft((n) => n - 1), 1000);
    return () => clearInterval(tick);
  }, [phase, nolimit, end]);
  useEffect(() => { if (left <= 0 && !end) setEnd(t('Time is up. Unanswered ones are not recorded.')); }, [left, end]);
  const onDone = useCallback(() => {
    answered.current += 1;
    if (answered.current >= items.length && left > 0) setEnd(t('Done. Your answers are saved.'));
  }, [items.length, left]);

  const text = phase === 'loading' ? '' : phase === 'error' ? fail : phase === 'empty' ? t('Nothing is due right now.') : end ?? (nolimit ? t('No time limit') : clock(left));
  return (
    <div className="cold-unfold" ref={box}>
      <Board id="b-cold" title={t('90-second check')} action={<Button className="cold-close" aria-label={t('Close the 90-second check')} onClick={onClose}>{t('Close')}</Button>}>
        <div className="cold">
          <p className="cold-timer" role="timer">{text}</p>
          {phase === 'run' && (
            <label className="toggle">
              <input type="checkbox" checked={nolimit} disabled={!!end} onChange={(e) => setNolimit(e.target.checked)} /> {t('No time limit')}
            </label>
          )}
          {phase === 'run' && items.map((it) => <Item key={it.id} it={it} over={!!end} onDone={onDone} />)}
        </div>
      </Board>
    </div>
  );
}
