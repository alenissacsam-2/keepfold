import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Input, Pill, Row as SettingsRow, Seg, State, Unfold } from '../kit';
import { Alert, Button, Empty, Panel, Pre, lead } from '../settings/ui';
import { job } from '../actions';
import { api } from '../api';
import { confirmDialog, toast } from '../feedback';
import { meta, t, tc, tn, tr } from '../i18n';
import { jobFailed, onJobEnd, useJobWait, type Job } from '../job';
import { loadSection } from '../lifecycle';
import { JoinNetwork } from './devices-join';
import { moment } from './moment';
import './devices.css';

/* Settings > Devices: the computers that share this vault through a sync folder (keepfold.sync). The new computer waits until the first one has
   answered its request (this screen does that on its own when it sees the request), then shows a 6-digit code; the first one types it here. A device that is revoked gets no new data. The folder holds public keys and encrypted files only, and no screen shows a key.
   "How your computers meet" lists the ways the same files travel (the same network, a USB drive, the sync folder, a git remote) with one Sync now over all of them. The server sends a git remote as its host name only. */
type Device = { kid: string; name: string; revoked_at?: string | null; this_device: boolean; last_sync?: number | null };
type Waiting = { kid: string; name: string; short: string; v: number | null; ref: string | null; ready: boolean };
type Lan = { listen: boolean; overlay: boolean; discover: boolean; listening: boolean; blocked_hint: boolean; blocked_at?: number | null; addresses: string[]; window: { label: string; left: number } | null; peers: { name: string; last_sync?: number | null }[] };
type Usb = { state: 'plugged' | 'unplugged' | 'not_set_up'; label: string | null; foreign: boolean };
type Ways = { lan: Lan; usb: Usb; folder: { path: string; exists: boolean; kind: string } | null; git: string | null };
type Last = { at: number; ways: string[]; problem: { way: string; text: string; error: boolean } | null };
type Data = { folder?: string | null; folder_exists: boolean; enrolled: boolean; last_ok?: number | null; devices: Device[]; waiting: Waiting[]; ways?: Ways | null; last_round?: Last | null };

const reload = () => loadSection('devices');
const WATCH_MS = 4000; // the same interval as Phone's pairing watch (phone.tsx)
const GIVE_UP_MS = 120000; // the new computer stops waiting for an answer after two minutes and says what to try
const SYNC_JOB = 'Syncing your computers'; // the name the server gives the round's job (routes/devices.py)
const WAYS: Record<string, string> = { lan: t('Same network'), usb: t('USB drive'), git: t('Git remote') };
const KINDS: Record<string, string> = { syncthing: 'Syncthing', onedrive: 'OneDrive', dropbox: 'Dropbox', googledrive: 'Google Drive', icloud: 'iCloud' };
const way = (id: string) => WAYS[id] ?? id;

/** The folder field and the code field are forms: Enter sends, a mistake shows under the field, and the server's own refusal (a wrong code, a folder with no list) shows there too. */
function useForm(run: () => Promise<void>) {
  const [error, setError] = useState('');
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    try { await run(); } catch (x) { setError((x as Error).message); }
  };
  return { error, submit, fail: setError };
}

/** The first computer answers a new computer's request as soon as it shows here (the server keeps the same answer for the same request, and allows three in half an hour), then asks for the code once the new computer has shown it. */
function Approve({ w, only }: { w: Waiting; only: boolean }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const form = useForm(async () => {
    if (!/^\d{6}$/.test(code)) { form.fail(t('Type the 6 digits shown on {name}.', { name: w.name })); return; }
    setBusy(true);
    try {
      const r = await api<{ joined_code?: string }>('/api/devices/approve', { kid: w.kid, code });
      if (r.joined_code) toast(t('Added {name}. Type {code} on it to finish.', { name: w.name, code: r.joined_code }), { kind: 'ok', ms: 120000 }); // a same-network computer asks for this code before it joins
      else toast.ok(t('Added {name}.', { name: w.name }));
      void reload();
    } finally { setBusy(false); }
  });
  const { fail } = form;
  useEffect(() => {
    if (w.v !== 2) return;
    api('/api/devices/challenge', { kid: w.kid }).catch((x: Error) => fail(x.message));
  }, [w.kid, w.ref, w.v, fail]);
  const id = `dv-code-${w.kid}`;
  const err = <p id={`${id}-e`} className="dv-err" role="alert">{form.error && <><Alert />{form.error}</>}</p>;
  if (w.v !== 2) return <div className="dv-form"><p>{t('{name} asked in an older way that is not safe any more. Update Keepfold on it, then ask again.', { name: w.name })}</p></div>;
  if (!w.ready) return <div className="dv-form"><p role="status">{t('Waiting for {name} to show its code…', { name: w.name })}</p>{err}</div>;
  return (
    <form className="dv-form" onSubmit={form.submit} noValidate>
      <label htmlFor={id}>{t('Code shown on {name}', { name: w.name })}</label>
      <p className="help">{t('Its ID is {id}. It must be the same on that computer. If it is not, or you do not know it, do not add it.', { id: w.short })}</p>
      <div className="st-field-row">
        <Input id={id} className="st-in dv-in" value={code} inputMode="numeric" autoComplete="off" maxLength={6} spellCheck={false}
          aria-invalid={form.error ? true : undefined} aria-describedby={`${id}-e`} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} />
        <Button type="submit" variant={lead(only)} aria-busy={busy || undefined}>{t('Add this computer')}</Button>
      </div>
      {err}
    </form>
  );
}

/** A pairing window of this computer: its short ID big, and the minutes left. The new computer picks this ID on its list; the request then shows below like any other. */
function Window({ lan }: { lan: Lan }) {
  const [error, setError] = useState('');
  const open = async () => {
    setError('');
    try { await api('/api/devices/lan/pair-window', {}); await reload(); } catch (x) { setError((x as Error).message); }
  };
  if (lan.window) {
    const mins = Math.max(1, Math.ceil(lan.window.left / 60));
    return (
      <div className="pad dv-shown" id="dv-window">
        <p className="dv-id t-display">{lan.window.label}</p>
        <p>{t('On the new computer, choose this ID.')}</p>
        <p className="help" role="status">{tn(mins, 'The window stays open for {n} more minute.', 'The window stays open for {n} more minutes.')}</p>
      </div>
    );
  }
  return (
    <div className="pad dv-form" id="dv-window">
      {lan.listening ? (
        <>
          <p className="help">{t('Open it for 10 minutes so a new computer on this network can ask to join.')}</p>
          <Button id="dv-pair-open" onClick={open}>{t('Open a pairing window')}</Button>
        </>
      ) : <p className="help">{lan.listen ? t('Same network is on, but this computer may be blocking it. Allow Keepfold in the firewall, then try again.') : t('Turn on Same network above to open a pairing window.')}</p>}
      <p id="dv-pair-e" className="dv-err" role="alert">{error && <><Alert />{error}</>}</p>
    </div>
  );
}

function AddAnother({ d }: { d: Data }) {
  return (
    <Panel title={t('Add another computer')} id="dv-add">
      {d.ways && <Window lan={d.ways.lan} />}
      {d.waiting.length === 0 ? (
        <Empty kind="none">{t('No computer is waiting. On the new one, open Devices and choose Show code. Its request reaches this computer through the sync folder.')}</Empty>
      ) : (
        d.waiting.map((w) => <Approve key={`${w.kid}-${w.ref}`} w={w} only={d.waiting.length === 1} />)
      )}
    </Panel>
  );
}

/** On a computer that is not on the list yet: the folder the first computer set up, then the wait for its answer, then the code to read out. */
type Shown = { approver: string; short: string; folder: string; code?: string; late?: boolean };
function JoinHere() {
  const [how, setHow] = useState('folder');
  const [folder, setFolder] = useState('');
  const [shown, setShown] = useState<Shown | null>(null);
  const form = useForm(async () => {
    if (!folder.trim()) { form.fail(t('Type the sync folder.')); return; }
    setShown({ ...(await api<{ approver: string; short: string }>('/api/devices/pair', { folder })), folder });
  });
  const { fail } = form;
  const asked = shown?.folder;
  const waiting = !!shown && !shown.code;
  useEffect(() => { // ask for the code until the first computer's answer has come back, for two minutes
    if (!waiting) return;
    const since = Date.now();
    let live = true;
    const look = async () => {
      try {
        const r = await api<{ code?: string }>('/api/devices/pair/code', { folder: asked });
        if (live && r.code) setShown((x) => x && { ...x, code: r.code });
      } catch (x) { if (live) fail((x as Error).message); }
      if (live && Date.now() - since > GIVE_UP_MS) setShown((x) => x && { ...x, late: true });
    };
    void look();
    const id = setInterval(() => void look(), WATCH_MS);
    return () => { live = false; clearInterval(id); };
  }, [waiting, asked, fail]);
  return (
    <Panel title={t('Add this computer')} id="dv-join">
      <div className="dv-join-seg">
        <Seg id="dv-join-how" label={t('How to add this computer')} value={how} onChange={setHow}
          items={[{ id: 'net', label: t('On this network') }, { id: 'folder', label: t('Through a folder or drive') }]} />
      </div>
      {how === 'net' && <JoinNetwork reload={reload} />}
      {how === 'folder' && <><form className="dv-form pad" onSubmit={form.submit} noValidate>
        <label htmlFor="dv-folder">{t('Sync folder')}</label>
        <p className="help" id="dv-folder-h">{t('The folder your first computer set up and your sync tool carries.')}</p>
        <div className="st-field-row">
          <Input id="dv-folder" className="st-in wide" value={folder} autoComplete="off" spellCheck={false}
            aria-invalid={form.error ? true : undefined} aria-describedby="dv-folder-h dv-folder-e" onChange={(e) => setFolder(e.target.value)} />
          <Button type="submit" variant="primary">{t('Show code')}</Button>
        </div>
        <p id="dv-folder-e" className="dv-err" role="alert">{form.error && <><Alert />{form.error}</>}</p>
      </form></>}
      {how === 'folder' && shown && (
        <div className="pad dv-shown" id="dv-shown">
          {shown.code ? (
            <>
              <p className="dv-code t-display" aria-label={shown.code.split('').join(' ')}>{shown.code}</p>
              <p>{t('Type this code only on {name}, in Devices in Keepfold.', { name: shown.approver })}</p>
            </>
          ) : (
            <>
              <p role="status">{t('Waiting for {name}. On it, open Devices in Keepfold.', { name: shown.approver })}</p>
              {shown.late && <p className="help">{t('If the other computer has not updated Keepfold, update it, then try again.')}</p>}
            </>
          )}
          <p>{t('This computer\'s ID is {id}. The other computer shows it too.', { id: shown.short })}</p>
          <p className="help">{t('When it says added, run this here to bring your notes over:')}</p>
          <Pre text={`keepfold devices join --folder "${shown.folder}" --into <an empty folder>`} />
        </div>
      )}
    </Panel>
  );
}

/** What a way's switch or form said back, under its row. */
const Err = ({ id, text }: { id: string; text: string }) => <p id={id} className="dv-err dv-rowerr" role="alert">{text && <><Alert />{text}</>}</p>;

const lanOn = () => confirmDialog({
  title: t('Let your other computers connect?'), ok: t('Turn on'),
  body: <p className="soft">{t('Windows or macOS will ask once to allow Keepfold on the network. On Windows, choose Private networks only.')}</p>,
  run: async () => {
    try { await api('/api/devices/lan', { on: true }); void reload(); } catch (e) { toast.error((e as Error).message); }
  },
});

function Lan({ lan }: { lan: Lan }) {
  const [error, setError] = useState('');
  const turn = async (on: boolean) => {
    setError('');
    if (on) { lanOn(); return false; } // the dialog turns it on; the switch stays off until the page shows it on
    try { await api('/api/devices/lan', { on }); void reload(); } catch (e) { setError((e as Error).message); return false; }
    return true;
  };
  const overlay = async (on: boolean) => {
    setError('');
    try { await api('/api/devices/lan/overlay', { on }); void reload(); } catch (e) { setError((e as Error).message); return false; }
    return true;
  };
  const discover = async (on: boolean) => {
    setError('');
    try { await api('/api/devices/lan/discover', { on }); void reload(); } catch (e) { setError((e as Error).message); return false; }
    return true;
  };
  const state = lan.blocked_hint ? <State s="warn" word={t('Windows may be blocking it')} />
    : !lan.listen ? <State s="off" /> : lan.listening ? <State s="ok" word={t('Listening')} /> : <State s="warn" word={t('Not listening')} />;
  return (
    <>
      <SettingsRow id="dv-lan" label={t('Same network')} state={state} check={{ checked: lan.listen, switch: true, id: 'dv-lan-switch', quiet: true, onChange: turn }}
        detail={<>
          <p>{t('Let my other computers connect on this network')}</p>
          {lan.listening && lan.addresses.length > 0 && <p>{tr('Listening on {addresses}', { addresses: <span data-user-content>{lan.addresses.join(', ')}</span> })}</p>}
          {lan.listen && lan.peers.map((p) => <p key={p.name}>{tr('Last sync with {name} {time}', { name: <span data-user-content>{p.name}</span>, time: p.last_sync ? moment(p.last_sync) : t('not yet') })}</p>)}
        </>} />
      <SettingsRow id="dv-lan-overlay" state={<span aria-hidden="true" />} label={t('Also accept Tailscale addresses')}
        check={{ checked: lan.overlay, disabled: !lan.listen, id: 'dv-lan-overlay-box', quiet: true, onChange: overlay }} />
      <SettingsRow id="dv-lan-discover" state={<span aria-hidden="true" />} label={t('Look for my other computers on this network')}
        check={{ checked: lan.discover, id: 'dv-lan-discover-box', quiet: true, onChange: discover }} />
      <Err id="dv-lan-e" text={error} />
    </>
  );
}

function UsbRow({ usb, busy, sync }: { usb: Usb; busy: boolean; sync: () => unknown }) {
  const [form, setForm] = useState(false);
  const [path, setPath] = useState('');
  const use = useForm(async () => {
    if (!path.trim()) { use.fail(t('Type the drive or a folder on it.')); return; }
    const r = await api<{ label: string }>('/api/devices/usb/setup', { path });
    toast.ok(t('Set up {drive} as a sync drive.', { drive: r.label }));
    setForm(false);
    void reload();
  });
  const state = usb.state === 'plugged' ? <State s="ok" word={t('Plugged in ({label})', { label: usb.label ?? '' })} />
    : usb.foreign ? <State s="warn" word={t('A Keepfold drive of another notes folder')} />
    : <State s="off" word={usb.state === 'unplugged' ? t('Not plugged in') : t('Not set up')} />;
  const action = usb.state === 'plugged' ? <Button id="dv-usb-sync" aria-busy={busy || undefined} onClick={sync}>{t('Sync with drive')}</Button>
    : usb.state === 'not_set_up' ? <Button id="dv-usb-use" aria-expanded={form} aria-controls="dv-usb-form" onClick={() => setForm((x) => !x)}>{t('Use a drive')}</Button> : undefined;
  return (
    <>
      <SettingsRow id="dv-usb" label={t('USB drive')} state={state} actions={action} />
      {form && usb.state === 'not_set_up' && (
        <Unfold><form className="dv-form pad" id="dv-usb-form" onSubmit={use.submit} noValidate>
          <label htmlFor="dv-usb-path">{t('Drive or folder on it')}</label>
          <p className="help" id="dv-usb-h">{t('Keepfold makes a Keepfold Sync folder there.')}</p>
          <div className="st-field-row">
            <Input id="dv-usb-path" className="st-in wide" value={path} autoComplete="off" spellCheck={false}
              aria-invalid={use.error ? true : undefined} aria-describedby="dv-usb-h dv-usb-e" onChange={(e) => setPath(e.target.value)} />
            <Button type="submit" variant="primary">{t('Use this drive')}</Button>
          </div>
          <p id="dv-usb-e" className="dv-err" role="alert">{use.error && <><Alert />{use.error}</>}</p>
        </form></Unfold>
      )}
    </>
  );
}

function FolderRow({ f }: { f: NonNullable<Ways['folder']> }) {
  const kind = KINDS[f.kind];
  return (
    <SettingsRow id="dv-folder-row" label={<>{t('Sync folder')}{kind && <> <Pill className="dv-kind">{kind}</Pill></>}</>} value={<span data-user-content>{f.path}</span>}
      state={f.exists ? undefined : <State s="warn" word={t('Missing')} />}
      detail={<>
        <p>{f.exists ? t('Holds public keys and encrypted files only.') : t('This computer cannot see the folder now. Plug it in, or wait for your sync tool.')}</p>
        {f.kind === 'syncthing' && <p>{t('Syncthing carries this folder. See Sync between your computers in the guide.')}</p>}
      </>} />
  );
}

function GitRow({ host }: { host: string | null }) {
  return host ? (
    <SettingsRow id="dv-git" label={t('Git remote')} state={<State s="ok" word={tc('state', 'Set up')} />} value={<span data-user-content>{host}</span>} />
  ) : (
    <SettingsRow id="dv-git" label={t('Git remote')} state={<State s="off" word={t('Not set up')} />}
      detail={<><p>{t('To use a private git repository, run this command.')}</p><Pre text="keepfold sync git setup <remote>" /></>} />
  );
}

function LastRound({ last }: { last?: Last | null }) {
  if (!last) return <p className="pad dv-last help" id="dv-last">{t('No sync yet')}</p>;
  if (last.problem) {
    return (
      <p className="pad dv-last" id="dv-last" role="status">
        <State s="warn" /> <span data-user-content>{way(last.problem.way)}: {last.problem.text}</span>
      </p>
    );
  }
  const time = moment(last.at);
  const ways = new Intl.ListFormat(meta().locale, { type: 'conjunction' }).format(last.ways.map(way));
  return <p className="pad dv-last" id="dv-last" role="status">{last.ways.length ? t('Last sync {time} through {ways}', { time, ways }) : t('Last sync {time}', { time })}</p>;
}

/** The ways the same encrypted files travel between this vault's computers, and one Sync now over all of them (a job: the button is busy while it runs). */
function HowMeet({ d, w }: { d: Data; w: Ways }) {
  const busy = useJobWait() === SYNC_JOB;
  const drive = useRef(false); // the round was started by Sync with drive: it ends with Safe to unplug
  useEffect(() => {
    const f = (j: Job) => {
      if (j.name !== SYNC_JOB) return;
      if (drive.current && !jobFailed(j)) toast.ok(t('Synced with drive. Safe to unplug.'));
      drive.current = false;
    };
    onJobEnd.push(f);
    return () => { onJobEnd.splice(onJobEnd.indexOf(f), 1); };
  }, []);
  const sync = (viaDrive: boolean) => { drive.current = viaDrive; return job('/api/devices/sync-now'); };
  return (
    <Panel title={t('How your computers meet')} id="dv-ways"
      action={<Button id="dv-sync-now" aria-busy={busy || undefined} onClick={() => sync(false)}>{t('Sync now')}</Button>}>
      <LastRound last={d.last_round} />
      <Lan lan={w.lan} />
      <UsbRow usb={w.usb} busy={busy} sync={() => sync(true)} />
      {w.folder && <FolderRow f={w.folder} />}
      <GitRow host={w.git} />
    </Panel>
  );
}

const revoke = (x: Device) => confirmDialog({
  title: t('Revoke {name}?', { name: x.name }), ok: t('Revoke'),
  body: <p className="soft">{t('It gets no new data from now on, and anything it sends is ignored. What it already has stays on it. To use it again, add it as a new computer.')}</p>,
  run: async () => {
    try {
      await api('/api/devices/revoke', { kid: x.kid });
      toast.ok(t('Revoked {name}.', { name: x.name }));
      void reload();
    } catch (e) { toast.error((e as Error).message); }
  },
});

function Row({ x, d }: { x: Device; d: Data }) {
  const seen = x.this_device ? d.last_ok : x.last_sync;
  const detail = x.revoked_at ? t('Revoked {time}', { time: moment(x.revoked_at) }) : seen ? t('Last sync {time}', { time: moment(seen) }) : t('No sync yet');
  return (
    <SettingsRow id={`dv-${x.kid}`} label={x.name} detail={detail}
      state={<State s={x.revoked_at ? 'off' : 'ok'} word={x.revoked_at ? t('Revoked') : x.this_device ? t('This computer') : t('Paired')} />}
      actions={!x.this_device && !x.revoked_at && d.enrolled ? <Button onClick={() => revoke(x)} aria-label={t('Revoke {name}', { name: x.name })}>{t('Revoke')}</Button> : undefined} />
  );
}

function Devices({ d }: { d: Data }) {
  // while a computer waits to be approved, ask again every few seconds, as Phone does for its pairing code
  const waiting = d.waiting.length > 0 || !!d.ways?.lan.window; // or a pairing window of this computer is open
  useEffect(() => {
    if (!waiting) return;
    const id = setInterval(() => void reload(), WATCH_MS);
    return () => clearInterval(id);
  }, [waiting]);
  return (
    <>
      <Panel title={t('Your devices')} id="dv-list" note={d.enrolled ? undefined : t('Not syncing yet')}>
        {d.devices.length === 0 ? (
          <div className="pad">
            <p className="help">{t('No devices yet. On your first computer, choose a sync folder with this command. On a new computer, add it below instead.')}</p>
            <Pre text={'keepfold sync setup --folder <a folder outside your notes folder>'} />
          </div>
        ) : d.devices.map((x) => <Row key={x.kid} x={x} d={d} />)}
      </Panel>
      {d.ways && <HowMeet d={d} w={d.ways} />}
      {d.enrolled ? <AddAnother d={d} /> : <JoinHere />}
    </>
  );
}

export const devicesScreen = (d: Data) => <Devices d={d} />;
