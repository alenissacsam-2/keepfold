import { useEffect, useState, type FormEvent } from 'react';
import { Input, Row as SettingsRow, State } from '../kit';
import { Alert, Button, Empty, Panel, Pre, lead } from '../settings/ui';
import { api } from '../api';
import { confirmDialog, toast } from '../feedback';
import { t } from '../i18n';
import { loadSection } from '../lifecycle';
import { moment } from './moment';
import './devices.css';

/* Settings > Devices: the computers that share this vault through a sync folder (keepfold.sync). The new computer shows a 6-digit code; the first
   one types it here. A device that is revoked gets no new data. The folder holds public keys and encrypted files only, and no screen shows a key. */
type Device = { kid: string; name: string; revoked_at?: string | null; this_device: boolean; last_sync?: number | null };
type Data = { folder?: string | null; folder_exists: boolean; enrolled: boolean; last_ok?: number | null; devices: Device[]; waiting: { kid: string; name: string; short: string }[] };

const reload = () => loadSection('devices');
const WATCH_MS = 4000; // the same interval as Phone's pairing watch (phone.tsx)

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

function Approve({ w, only }: { w: { kid: string; name: string; short: string }; only: boolean }) {
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const form = useForm(async () => {
    if (!/^\d{6}$/.test(code)) { form.fail(t('Type the 6 digits shown on {name}.', { name: w.name })); return; }
    setBusy(true);
    try {
      await api('/api/devices/approve', { kid: w.kid, code });
      toast.ok(t('Added {name}.', { name: w.name }));
      void reload();
    } finally { setBusy(false); }
  });
  const id = `dv-code-${w.kid}`;
  return (
    <form className="dv-form" onSubmit={form.submit} noValidate>
      <label htmlFor={id}>{t('Code shown on {name}', { name: w.name })}</label>
      <p className="help">{t('Its ID is {id}. It must be the same on that computer. If it is not, or you do not know it, do not add it.', { id: w.short })}</p>
      <div className="st-field-row">
        <Input id={id} className="st-in dv-in" value={code} inputMode="numeric" autoComplete="off" maxLength={6} spellCheck={false}
          aria-invalid={form.error ? true : undefined} aria-describedby={`${id}-e`} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} />
        <Button type="submit" variant={lead(only)} aria-busy={busy || undefined}>{t('Add this computer')}</Button>
      </div>
      <p id={`${id}-e`} className="dv-err" role="alert">{form.error && <><Alert />{form.error}</>}</p>
    </form>
  );
}

function AddAnother({ d }: { d: Data }) {
  return (
    <Panel title={t('Add another computer')} id="dv-add">
      {d.waiting.length === 0 ? (
        <Empty kind="none">{t('No computer is waiting. On the new one, open Devices and choose Show code. Its request reaches this computer through the sync folder.')}</Empty>
      ) : (
        d.waiting.map((w) => <div key={w.kid} className="pad"><Approve w={w} only={d.waiting.length === 1} /></div>)
      )}
    </Panel>
  );
}

/** On a computer that is not on the list yet: the folder the first computer set up, then the code to read out. */
function JoinHere() {
  const [folder, setFolder] = useState('');
  const [shown, setShown] = useState<{ code: string; approver: string; short: string; folder: string } | null>(null);
  const form = useForm(async () => {
    if (!folder.trim()) { form.fail(t('Type the sync folder.')); return; }
    setShown({ ...(await api<{ code: string; approver: string; short: string }>('/api/devices/pair', { folder })), folder });
  });
  return (
    <Panel title={t('Add this computer')} id="dv-join">
      <form className="dv-form pad" onSubmit={form.submit} noValidate>
        <label htmlFor="dv-folder">{t('Sync folder')}</label>
        <p className="help" id="dv-folder-h">{t('The folder your first computer set up and your sync tool carries.')}</p>
        <div className="st-field-row">
          <Input id="dv-folder" className="st-in wide" value={folder} autoComplete="off" spellCheck={false}
            aria-invalid={form.error ? true : undefined} aria-describedby="dv-folder-h dv-folder-e" onChange={(e) => setFolder(e.target.value)} />
          <Button type="submit" variant="primary">{t('Show code')}</Button>
        </div>
        <p id="dv-folder-e" className="dv-err" role="alert">{form.error && <><Alert />{form.error}</>}</p>
      </form>
      {shown && (
        <div className="pad dv-shown" id="dv-shown">
          <p className="dv-code t-display" aria-label={shown.code.split('').join(' ')}>{shown.code}</p>
          <p>{t('On {name}, open Devices in Keepfold and type this code. Keep it to yourself until then.', { name: shown.approver })}</p>
          <p>{t('This computer\'s ID is {id}. The other computer shows it too.', { id: shown.short })}</p>
          <p className="help">{t('When it says added, run this here to bring your notes over:')}</p>
          <Pre text={`keepfold devices join --folder "${shown.folder}" --into <an empty folder>`} />
        </div>
      )}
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
  const waiting = d.waiting.length > 0;
  useEffect(() => {
    if (!waiting) return;
    const id = setInterval(() => void reload(), WATCH_MS);
    return () => clearInterval(id);
  }, [waiting]);
  const folder = d.folder && (
    <SettingsRow id="dv-folder-row" label={t('Sync folder')} value={<span data-user-content>{d.folder}</span>}
      state={d.folder_exists ? undefined : <State s="warn" word={t('Missing')} />}
      detail={d.folder_exists ? t('Holds public keys and encrypted files only.') : t('This computer cannot see the folder now. Plug it in, or wait for your sync tool.')} />
  );
  return (
    <>
      <Panel title={t('Your devices')} id="dv-list" note={d.enrolled ? undefined : t('Not syncing yet')}>
        {d.devices.length === 0 ? (
          <div className="pad">
            <p className="help">{t('No devices yet. On your first computer, choose a sync folder with this command. On a new computer, add it below instead.')}</p>
            <Pre text={'keepfold sync setup --folder <a folder outside your notes folder>'} />
          </div>
        ) : d.devices.map((x) => <Row key={x.kid} x={x} d={d} />)}
        {folder}
      </Panel>
      {d.enrolled ? <AddAnother d={d} /> : <JoinHere />}
    </>
  );
}

export const devicesScreen = (d: Data) => <Devices d={d} />;
