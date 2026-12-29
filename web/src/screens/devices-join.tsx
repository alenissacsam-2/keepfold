import { useEffect, useRef, useState, type FormEvent, type RefObject } from 'react';
import { Input, Row as SettingsRow } from '../kit';
import { Alert, Button, Empty } from '../settings/ui';
import { api } from '../api';
import { toast } from '../feedback';
import { t } from '../i18n';
import { cancelJob, poll } from '../job';

/* Settings > Devices > Add this computer > On this network: a new computer looks for the computers that have a pairing window open,
   joins one (a job on the server) and types the second "joined" code that only the first computer shows. The server sends short IDs and
   addresses only; no key is ever on this page. Polling runs only while a join runs. */
type Found = { label: string; host: string };
type Look = { found: Found[]; discover_turned_on: boolean };
type Step = 'none' | 'asking' | 'code' | 'approved' | 'joined' | 'failed';
type Join = { state: Step; code: string; short: string; host_name: string; tries_left: number; error: string; running?: boolean };
const LIVE: Step[] = ['asking', 'code', 'approved'];
const JOIN_MS = 1500; // a person waits at two screens: faster than the 4 s of the pairing watch
const JOIN = '/api/devices/lan/join';

const RowErr = ({ id, text }: { id: string; text: string }) => <p id={id} className="dv-err dv-rowerr" role="alert">{text && <><Alert />{text}</>}</p>;

/** The computers with a pairing window open, by short ID; Join asks the one picked (a refusal shows under its row). */
function Finder({ onJoin }: { onJoin: (host: string) => Promise<void> }) {
  const [look, setLook] = useState<Look | null>(null);
  const [looking, setLooking] = useState(false);
  const [lookErr, setLookErr] = useState('');
  const [rowErr, setRowErr] = useState({ host: '', text: '' });
  const search = async () => {
    setLooking(true); setLookErr(''); setRowErr({ host: '', text: '' });
    try { setLook(await api<Look>('/api/devices/lan/look', {})); } catch (x) { setLookErr((x as Error).message); }
    setLooking(false);
  };
  const join = async (f: Found) => {
    setRowErr({ host: '', text: '' });
    try { await onJoin(f.host); } catch (x) { setRowErr({ host: f.host, text: (x as Error).message }); }
  };
  return (
    <div className="dv-form pad dv-join-net" id="dv-join-net">
      <p id="dv-look-h">{t('On the first computer, open Devices and choose Open a pairing window. Then look for it here.')}</p>
      <div className="st-field-row">
        <Button id="dv-look" variant="primary" aria-busy={looking || undefined} aria-describedby="dv-look-h" onClick={search}>{t('Look for computers')}</Button>
      </div>
      <RowErr id="dv-look-e" text={lookErr} />
      {look?.discover_turned_on && <p className="help" role="status">{t('Looking for computers on this network was off, so Look turned it on. To turn it off, run keepfold sync lan discover off.')}</p>}
      {look && look.found.length === 0 && <Empty kind="none">{t('No computer here has a pairing window open. Open one on your first computer: Devices > Open a pairing window.')}</Empty>}
      {look?.found.map((f, i) => (
        <div key={f.host} id={`dv-found-${i}`}>
          <SettingsRow id={`dv-found-row-${i}`} label={<span data-user-content>{f.label}</span>} value={<span data-user-content>{f.host}</span>}
            actions={<Button onClick={() => void join(f)} aria-label={t('Join {name}', { name: f.label })}>{t('Join')}</Button>} />
          <RowErr id={`dv-found-e-${i}`} text={rowErr.host === f.host ? rowErr.text : ''} />
        </div>
      ))}
    </div>
  );
}

/** The joined code, typed from the first computer after it added this one; a wrong one shows under the field with the tries left. */
function JoinedCode({ name, again }: { name: string; again: () => unknown }) {
  const [typed, setTyped] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => field.current?.focus(), []);
  const send = async (e: FormEvent) => {
    e.preventDefault();
    setErr('');
    if (!/^\d{6}$/.test(typed)) { setErr(t('Type the 6 digits shown on {name}.', { name })); return; }
    setBusy(true);
    try { await api('/api/devices/lan/join/code', { code: typed }); setTyped(''); } catch (x) { setErr((x as Error).message); }
    setBusy(false);
    again();
  };
  return (
    <form className="dv-form" onSubmit={send} noValidate>
      <label htmlFor="dv-joined">{t('Joined code shown on {name}', { name })}</label>
      <p className="help" id="dv-joined-h">{t('It shows this second code once it has added this computer. Type it here to finish.')}</p>
      <div className="st-field-row">
        <Input id="dv-joined" ref={field} className="st-in dv-in" value={typed} inputMode="numeric" autoComplete="off" maxLength={6} spellCheck={false}
          aria-invalid={err ? true : undefined} aria-describedby="dv-joined-h dv-joined-e" onChange={(e) => setTyped(e.target.value.replace(/\D/g, ''))} />
        <Button type="submit" variant="primary" aria-busy={busy || undefined}>{t('Finish joining')}</Button>
      </div>
      <RowErr id="dv-joined-e" text={err} />
    </form>
  );
}

/** A join that runs: the session code to compare with the first computer, then the joined code; a failed one says why and starts again. */
function Joining({ j, panel, refresh, restart }: { j: Join; panel: RefObject<HTMLDivElement | null>; refresh: () => unknown; restart: () => void }) {
  const name = j.host_name;
  return (
    <div className="pad dv-shown dv-join-net" id="dv-join-net" ref={panel} tabIndex={-1}>
      {j.state === 'asking' && <p role="status">{t('Connecting to the first computer…')}</p>}
      {(j.state === 'code' || j.state === 'approved') && (
        <>
          <p>{t('Connected to {name}. Check that this is the ID shown on the first computer.', { name })}</p>
          <p>{t('This computer\'s ID is {id}. The other computer shows it too.', { id: j.short })}</p>
          <p className="dv-code t-display" aria-label={j.code.split('').join(' ')}>{j.code}</p>
          <p>{t('Type this code only on {name}, in Devices in Keepfold.', { name })}</p>
        </>
      )}
      {j.state === 'code' && <p role="status">{t('Waiting for {name} to add this computer.', { name })}</p>}
      {j.state === 'approved' && <JoinedCode name={name} again={refresh} />}
      {j.state === 'failed' && <><RowErr id="dv-join-e" text={j.error} /><div><Button id="dv-join-again" onClick={restart}>{t('Start again')}</Button></div></>}
      {LIVE.includes(j.state) && <div><Button id="dv-join-cancel" onClick={cancelJob}>{t('Cancel')}</Button></div>}
    </div>
  );
}

export function JoinNetwork({ reload }: { reload: () => unknown }) {
  const [j, setJ] = useState<Join | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const last = useRef<Step>('none');
  const live = !!j && LIVE.includes(j.state);
  const read = async () => {
    try { setJ(await api<Join>(JOIN)); } catch { /* the next look tries again */ }
  };
  useEffect(() => { // a join already running (the page was reloaded) goes on; a finished one is not shown again
    api<Join>(JOIN).then((v) => { if (LIVE.includes(v.state)) setJ(v); }, () => undefined);
  }, []);
  useEffect(() => {
    if (!live) return;
    const id = setInterval(() => void read(), JOIN_MS);
    return () => clearInterval(id);
  }, [live]);
  useEffect(() => { // a join that ended well says so once, and the page shows the new device list
    const was = last.current;
    last.current = j?.state ?? 'none';
    if (j?.state === 'joined' && was !== 'none' && was !== 'joined') {
      toast.ok(t('Joined {name}', { name: j.host_name }));
      void reload();
    }
  }, [j, reload]);
  const start = async (host: string) => {
    await api(JOIN, { host });
    void poll();
    await read();
    requestAnimationFrame(() => panel.current?.focus());
  };
  if (j && j.state !== 'none' && j.state !== 'joined') return <Joining j={j} panel={panel} refresh={read} restart={() => { setJ(null); last.current = 'none'; }} />;
  return <Finder onJoin={start} />;
}
