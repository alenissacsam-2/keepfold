import { useEffect, useRef, useState } from 'react';
import { Btn, Input, Tile } from '../../kit';
import { t } from '../../i18n';
import { dapi } from '../api';
import { importOutcome, type JobView } from './importJob';

// "Import your ChatGPT history?": a chat export the owner downloaded, noticed in Downloads by its file name (the app reads the names inside the zip, never a chat, before Import is pressed).
// Home mounts it only while the import step is on the strip, a fresh vault's first minutes; nothing else looks in Downloads. A card, never automatic: Import starts the import, Not now sends it away for good.
// When the import is done, one question about the owner, saved as a line they wrote (POST /api/home/fact). Live only: the snapshot has no app to ask.
type Found = { path: string; file: string; name: string };
type Phase = 'offer' | 'importing' | 'ask' | 'saved' | 'closed';
const LOOK_MS = 20_000, POLL_MS = 700, MAX_CHARS = 300, SAVED_MS = 4000;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** The offer's state and the calls its buttons make. `onEngage` says whether a click has started something (Home keeps the card then, even after the import step leaves the strip). */
function useExportOffer(onEngage: (busy: boolean) => void) {
  const [found, setFound] = useState<Found | null>(null);
  const [phase, setPhase] = useState<Phase>('offer');
  const [error, setError] = useState('');
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => onEngage(phase !== 'offer' && phase !== 'closed'), [phase, onEngage]);

  // look for an export while none is offered: now, every LOOK_MS (the app looks at the folder at most once a minute), and when the tab comes back
  const looking = phase === 'offer' && !found;
  useEffect(() => {
    if (!looking) return;
    const look = () => { if (!document.hidden) dapi('/api/import/pickup').then((r) => alive.current && setFound(r.found ?? null), () => {}); };
    look();
    const id = setInterval(look, LOOK_MS);
    document.addEventListener('visibilitychange', look);
    return () => { clearInterval(id); document.removeEventListener('visibilitychange', look); };
  }, [looking]);

  async function importIt(f: Found) {
    setPhase('importing');
    setError('');
    try {
      await dapi('/api/import/pickup/add', { path: f.path });
      let job: JobView | null = null;
      do {
        await sleep(POLL_MS);
        job = (await dapi('/api/job')).job ?? null;
      } while (job?.running && alive.current);
      if (!alive.current) return;
      if (importOutcome(job) === 'failed') throw new Error(job?.error || job?.result?.error || t('The import did not finish.'));
      setPhase('ask');
    } catch (e) {
      if (!alive.current) return;
      setError((e as Error).message || t('The app is not answering.'));
      setPhase('offer');
    }
  }
  const notNow = (f: Found) => dapi('/api/import/pickup/dismiss', { path: f.path }).then(() => { setFound(null); setPhase('closed'); }, (e: Error) => setError(e.message));
  async function save(text: string) {
    try {
      await dapi('/api/home/fact', { text });
    } catch (e) {
      setError((e as Error).message);
      return;
    }
    setError('');
    setPhase('saved');
    setTimeout(() => alive.current && setPhase('closed'), SAVED_MS);
  }
  return { found, phase, error, importIt, notNow, save, skip: () => setPhase('closed') };
}

const Alert = ({ text }: { text: string }) => (text ? <p className="hm-when" role="alert">{text}</p> : null);

// the one question: a box, Skip, Save. What is typed is the owner's own line.
function Ask({ name, error, save, skip }: { name: string; error: string; save: (text: string) => void; skip: () => void }) {
  const [line, setLine] = useState('');
  return (
    <form className="hm-offer-ask" onSubmit={(e) => { e.preventDefault(); if (line.trim()) save(line.trim()); }}>
      <h2 id="offer-h" className="t-title">{t('Your {name} history is in. One question.', { name })}</h2>
      <label className="hm-when" htmlFor="offer-line">{t('What is one thing about you that your AI apps should always know?')}</label>
      <Input id="offer-line" value={line} maxLength={MAX_CHARS} placeholder={t('I am a third-year CSE student')} onChange={(e) => setLine(e.target.value)} />
      <Alert text={error} />
      <div className="hm-offer-acts">
        <Btn variant="ghost" sm type="button" onClick={skip}>{t('Skip')}</Btn>
        <Btn variant="secondary" sm type="submit" disabled={!line.trim()}>{t('Save')}</Btn>
      </div>
    </form>
  );
}

export default function ExportOffer({ onEngage }: { onEngage: (busy: boolean) => void }) {
  const o = useExportOffer(onEngage), { found, phase } = o;
  if (phase === 'closed' || (!found && phase === 'offer')) return null;
  const name = found?.name ?? '';
  return (
    <Tile as="section" className="hm-offer" aria-labelledby="offer-h" saving={phase === 'importing'}>
      {phase === 'offer' && found && (
        <>
          <div>
            <h2 id="offer-h" className="t-title">{t('Import your {name} history?', { name })}</h2>
            <p className="hm-when">{t('Keepfold saw {file} in your Downloads. It has read only the file names inside, not your chats. Nothing leaves this computer.', { file: found.file })}</p>
            <Alert text={o.error} />
          </div>
          <div className="hm-offer-acts">
            <Btn variant="ghost" sm onClick={() => void o.notNow(found)}>{t('Not now')}</Btn>
            <Btn variant="secondary" sm onClick={() => void o.importIt(found)}>{t('Import')}</Btn>
          </div>
        </>
      )}
      {phase === 'importing' && (
        <div>
          <h2 id="offer-h" className="t-title">{t('Importing your {name} history', { name })}</h2>
          <p className="hm-when" role="status">{t('This stays on your computer. It can take a minute.')}</p>
        </div>
      )}
      {phase === 'ask' && <Ask name={name} error={o.error} save={(text) => void o.save(text)} skip={o.skip} />}
      {phase === 'saved' && <h2 id="offer-h" className="t-title" role="status">{t('Saved. Your AI apps can use it from now on.')}</h2>}
    </Tile>
  );
}
