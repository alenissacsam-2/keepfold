import { Check } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Board } from '../../Board';
import Button from '../../Button';
import { announceLater, toast } from '../../feedback';
import { t } from '../../i18n';
import { dapi } from '../api';
import { pollNow } from '../store';
import { DashRow } from './ui';
import { GS_STEPS, fmtDay } from './model';

/* eslint-disable @typescript-eslint/no-explicit-any */
const errText = (e: unknown) => (e as Error).message;
// the focus after a card leaves: the page heading (the card that had it is gone)
const toTop = () => document.getElementById('h-home')?.focus({ preventScroll: true });

/* Get started on a new vault (the live home only): three steps, each ticked from the vault, until all
   three are ticked or Hide (app.first_run_hidden). Built once, so a live update keeps the typed line. */
export function GetStarted({ ticks, onHide }: { ticks: boolean[]; onHide: () => void }) {
  const [fact, setFact] = useState('');
  const [busy, setBusy] = useState(false);
  async function save(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    try {
      const r = await dapi('/api/home/fact', { text: fact });
      setFact('');
      toast(r.saved && r.saved.length ? t('Saved to your profile.') : t('Your profile has that line already.'));
      pollNow(); // the tick comes with the next data load
    } catch (err) { toast.error(errText(err)); }
    setBusy(false);
  }
  async function hide() {
    try { await dapi('/api/home/layout', { first_run_hidden: true }); } catch (e) { toast.error(errText(e)); return; }
    onHide();
    toast(t('Get started is hidden. Settings still has Connect AI apps and Setup.'));
    toTop();
  }
  const done = ticks.filter(Boolean).length;
  const mark = (i: number) => (ticks[i]
    ? <span className="step-mark step-done" aria-hidden="true"><Check size={14} strokeWidth={2.5} /></span>
    : <span className="step-mark" aria-hidden="true">{i + 1}</span>);
  const title = (i: number) => (
    <span className={ticks[i] ? 'step-ttl step-struck' : 'step-ttl'}>
      {ticks[i] && <span className="visually-hidden">{t('Done:')} </span>}
      {GS_STEPS[i]}
    </span>
  );
  return (
    <Board id="b-start" title={t('Get started')} note={t('{n} of 3 done', { n: String(done) })}>
      <ol className="steps">
        <li className="step">
          {mark(0)}
          <div className="step-body">
            {title(0)}
            <form className="gs-form" onSubmit={save}>
              <label className="qc-label" htmlFor="gs-fact">{t('Where you work or study, or what you are into')}</label>
              <div className="qc-row">
                <input id="gs-fact" type="text" maxLength={300} autoComplete="off" value={fact} onChange={(e) => setFact(e.target.value)} />
                <Button type="submit" variant="primary">{t('Save')}</Button>
              </div>
            </form>
          </div>
        </li>
        <li className="step">
          {mark(1)}
          <div className="step-body">{title(1)}<a className="btn btn-secondary" href="/manage#connect">{t('Connect')}</a></div>
        </li>
        <li className="step">
          {mark(2)}
          <div className="step-body">{title(2)}<a className="btn btn-secondary" href="/manage#setup">{t('Import')}</a></div>
        </li>
      </ol>
      <div className="hfoot"><Button variant="quiet" aria-label={t('Hide Get started')} onClick={hide}>{t('Hide')}</Button></div>
    </Board>
  );
}

/** The ticks as announcements: "Step 2 of 3 done: ..." when a step turns done (not at first sight). */
export function useTickAnnounce(ticks: boolean[] | null) {
  const was = useRef<boolean[] | null>(null);
  useEffect(() => {
    if (ticks && was.current) ticks.forEach((on, i) => { if (on && !was.current![i]) announceLater(t('Step {n} of 3 done: {step}.', { n: String(i + 1), step: GS_STEPS[i] })); });
    was.current = ticks;
  }, [ticks?.join()]); // eslint-disable-line react-hooks/exhaustive-deps
}

/* The night's letter (GET /api/night/letter: counts and public hub titles, set as text), from 04:00 to
   noon; no card when the night did nothing. */
export function MorningCard({ letter }: { letter: any }) {
  const needs = (letter.lines as any[]).some((ln) => ln.k || ln.id === 'stale' || ln.id === 'pages');
  return (
    <Board id="b-morning" title={letter.title || t('While you were away')}>
      {(letter.lines as any[]).map((ln, i) => <DashRow key={i} title={ln.text} />)}
      <div className="hfoot hlinks">
        {needs && <a className="linkbtn" href="/manage#review">{t('Answer them in Needs you')}</a>}
        <a className="linkbtn" href="/manage#tonight">{t('Undo last night in Today’s wrap-up')}</a>
      </div>
    </Board>
  );
}

/* A chat export found in Downloads, else the claude.ai export reminder (/api/import/pickup; the server
   looks at Downloads once a minute at most). One card at a time. */
export function PickupCard({ p, onGone }: { p: any; onGone: () => void }) {
  const f = p.found;
  const what = f && f.source === 'google-activity' ? 'history' : 'chats'; // Search, YouTube, Chrome
  const whatWord = what === 'history' ? t('history') : t('chats');
  const post = (path: string, body: unknown, said?: string) => async () => {
    try { await dapi(path, body); } catch (e) { toast.error(errText(e)); return; }
    onGone();
    toTop();
    if (said) toast(said);
  };
  return (
    <Board id="b-pickup" title={f ? t('Found in Downloads') : t('claude.ai chats')}>
      <DashRow
        title={f ? t('You downloaded a {name} export on {day}. Add its {what} to Keepfold?', { name: f.name, day: fmtDay(f.day), what: whatWord }) : t('Export your claude.ai chats so Keepfold keeps all of them (2 minutes)')}
        sub={f ? (f.host ? t('{file}, from {host}', { file: f.file, host: f.host }) : f.file) : undefined}
        right={f ? (
          <>
            <Button onClick={post('/api/import/pickup/add', { path: f.path }, t('Adding the {what}. Setup shows when it is done.', { what: whatWord }))}>{t('Add {what}', { what: whatWord })}</Button>
            <Button onClick={post('/api/import/pickup/dismiss', { path: f.path })}>{t('Not this one')}</Button>
          </>
        ) : (
          <>
            <a className="btn btn-secondary" href="/manage#import-claude">{t('Show me how')}</a>
            <Button onClick={post('/api/import/pickup/later', {})}>{t('Later')}</Button>
          </>
        )} />
    </Board>
  );
}

/** Home's pickup poll (live): now and every 60 s while the page is visible; a card shows when the
 *  server has one, and an unchanged answer does not redraw it (focus stays). */
export function usePickup(live: boolean): [any | null, () => void] {
  const [p, setP] = useState<any | null>(null);
  const last = useRef(''), shown = useRef(false);
  shown.current = !!p;
  useEffect(() => {
    if (!live) return;
    let dead = false;
    const load = async () => {
      if (document.hidden) return;
      let a: any;
      try { a = await dapi('/api/import/pickup'); } catch { return; }
      const key = JSON.stringify(a), has = !!(a.found || a.remind);
      if (dead || (key === last.current && (shown.current || !has))) return;
      last.current = key;
      setP(has ? a : null);
    };
    void load();
    const poll = setInterval(load, 60000);
    return () => { dead = true; clearInterval(poll); };
  }, [live]);
  return [p, () => setP(null)];
}

/** The night's letter, asked for once (live). */
export function useLetter(live: boolean): any | null {
  const [L, setL] = useState<any | null>(null);
  useEffect(() => {
    if (!live) return;
    dapi('/api/night/letter').then((l) => { if (l.morning && (l.lines || []).length) setL(l); }, () => {});
  }, [live]);
  return L;
}
