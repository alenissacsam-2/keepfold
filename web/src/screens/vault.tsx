import { useEffect, useRef, useState } from 'react';
import { State } from '../Board';
import { Banner, Card } from './card';
import Button from '../Button';
import SettingsRow from '../SettingsRow';
import { job, post } from '../actions';
import { download } from '../api';
import { setFidget, useFidget } from '../eyes';
import { savePulse, toast } from '../feedback';
import { useReduced } from '../hooks';
import { t, tn, tr } from '../i18n';
import { LastAction } from '../lastaction';
import { onJobEnd, poll } from '../job';
import { SOUND_MODES, play, setSoundMode, useSoundMode, type SoundMode } from '../sound';
import { loadSection } from '../lifecycle';
import { route, show } from '../route';
import { createStore, useStore } from '../store';

/* R13 Dashboard and notes folder (INVENTORY R13, S-3, G13): the Notes folder board (Folder with its
   inline Change folder field, the temp and reconnect warnings, Notes, Snapshot, Backups with
   "Test the newest backup", Health) and the History board. Rows are SettingsRow. */
type V = {
  path?: string | null; ok?: boolean; temp?: boolean; notes?: number; last_index?: string | null; backups?: number;
  exists?: boolean; last_backup?: string | null; backup_folder?: string | null; restore_test?: [string, string] | null;
  git?: { enabled: boolean; private_browsing: boolean };
};

const RECONNECT = t('Your AI apps still use your old folder. Open Connect AI apps and click Apply to move them.');
const VAULT_HELP = t('Keepfold adds its own folders and a git history there, and never changes notes you already have. Obsidian can open it too. Your current notes folder stays where it is.');
const TEST = 'Testing the newest backup'; // the server's job name, compared, never shown

// the change-folder field's state lives above the screen (app.js vaultChange): it survives a redraw
const vc = createStore({ open: false, text: '', reconnect: false });
const jobFailed = (j: { error?: string | null; result?: { ok?: boolean; cancelled?: boolean; need?: string } | null }) => {
  const r = j.result || {};
  return !!j.error || (r.ok === false && !r.cancelled && !r.need);
};

onJobEnd.push((j) => {
  if (jobFailed(j)) return; // the shell toasted the error
  const r = (j.result || {}) as { vault?: string; reconnect?: boolean };
  if (j.name === 'Setting up the vault' && r.vault) { // server.setup_vault's job
    vc.set({ open: false, text: '', reconnect: !!r.reconnect }); // AI apps still name the old folder: Connect's Apply moves them
    if (r.reconnect) toast(`${t('Keepfold now uses {path}.', { path: r.vault })} ${RECONNECT}`, { long: true, action: [t('Open Connect AI apps'), () => show('connect', true)] });
    else toast.ok(t('Keepfold now uses {path}.', { path: r.vault }));
  } else if (j.section === 'connect') vc.set({ reconnect: false });
  // a backup kept, or one that restores, is memory kept: the save pulse plays once
  if (route.get().current === 'vault' && (j.name === 'Backing up your notes folder' || j.name === TEST)) {
    setTimeout(() => savePulse(document.getElementById('backups-row')), 0);
  }
});

const closeChange = () => {
  vc.set({ open: false, text: '' });
  setTimeout(() => document.getElementById('change-folder')?.focus(), 0);
};

// Export snapshot: the desktop app asks where to save it (then a job writes it); the browser downloads it
async function exportSnapshot() {
  const r = await post<{ job?: boolean; download?: string; cancelled?: boolean }>('/api/vault/export', {});
  if (!r || r.cancelled) return;
  if (r.job) { void poll(); return; }
  try {
    const { blob, name } = await download(r.download ?? '');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name ?? 'keepfold-snapshot.html';
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    toast.ok(t('Snapshot saved to your downloads.'));
  } catch (e) { toast.error((e as Error).message); }
}

function Change() {
  const text = useStore(vc).text;
  const ref = useRef<HTMLInputElement>(null);
  const still = useReduced();
  useEffect(() => { const h = setTimeout(() => ref.current?.focus(), 0); return () => clearTimeout(h); }, []);
  return (
    <div className={'field' + (still ? '' : ' unfold')} id="vault-change"
      onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); closeChange(); } }}>
      <label htmlFor="vault-change-path">{t('Use another folder for your notes')}</label>
      <div className="inline">
        <input ref={ref} type="text" id="vault-change-path" value={text} placeholder="C:\Notes\MyNotes" spellCheck={false}
          aria-label={t('Use another folder for your notes')}
          onChange={(e) => vc.set({ text: e.target.value })}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && text.trim()) { e.preventDefault(); e.currentTarget.closest('.field')?.querySelector<HTMLButtonElement>('.btn-primary')?.click(); }
          }} />
        <Button variant="primary" disabled={!text.trim()} onClick={() => job('/api/setup/vault', { path: text.trim() })}>{t('Use this folder')}</Button>
        <Button variant="quiet" onClick={closeChange}>{t('Cancel')}</Button>
      </div>
      <p className="help">{VAULT_HELP}</p>
    </div>
  );
}

// the Backups row's line: the zips live outside the vault (D7 §6); backup_folder is null when backup.folder points inside it
function backupsLine(d: V) {
  if (!d.backup_folder) return t('backup.folder in config.yaml points inside your notes folder; pick a folder outside it');
  if (!d.backups) return t('No backup yet; they go to {folder}', { folder: d.backup_folder });
  return tn(d.backups, '{n} backup, the last on {date}, in {folder}', '{n} backups, the last on {date}, in {folder}', { date: d.last_backup, folder: d.backup_folder });
}

const noteCount = (n: number) => tn(Number(n), '{n} note', '{n} notes');

const soundName = (m: SoundMode) => (m === 'off' ? t('Off') : m === 'tactile' ? t('Tactile') : t('Subtle'));
// Sound and the mascot's fidget: two UI preferences kept in this browser (sound.ts, eyes.ts), not in the notes folder
function Feel() {
  const mode = useSoundMode();
  const fidget = useFidget();
  return (
    <>
      <SettingsRow id="row-sound" label={t('Sound')}
        detail={t('Short sounds when you keep, skip or switch something. They are made on this computer; nothing is downloaded. Tactile is louder and adds a click.')}
        actions={
          <div className="theme-choice sound-choice" role="radiogroup" aria-label={t('Sound')} data-i={SOUND_MODES.indexOf(mode)}>
            {SOUND_MODES.map((m) => (
              <button key={m} type="button" role="radio" aria-checked={mode === m} className="theme-opt"
                onClick={() => { setSoundMode(m); play('keep'); }}>{soundName(m)}</button>
            ))}
          </div>
        } />
      <SettingsRow id="row-fidget" label={t('Let the mascot fidget')}
        detail={t('On (the default): now and then the mascot makes a small move. Off: it only blinks and looks around.')}
        check={{ checked: fidget, onChange: (v) => setFidget(v), quiet: true }} />
    </>
  );
}

function Folder({ d }: { d: V }) {
  const { open, reconnect } = useStore(vc);
  // at most one primary on the board: the first warning's fix
  let first = true;
  const lead = () => (first ? ((first = false), 'primary' as const) : 'secondary' as const);
  const rt = d.restore_test;
  return (
    <Card title={t('Notes folder')} id="folder">
      <SettingsRow id="row-folder" label={t('Folder')}
        detail={<><span className="block path" data-user-content>{d.path}</span><span className="block">{t('Your notes live here as Markdown files.')}</span></>}
        actions={<>
          <Button onClick={() => post('/api/open', { what: 'vault' }).then((r: { obsidian?: boolean } | null) => {
            if (r && r.obsidian === false) toast(t('Obsidian is not installed, so it opened with this computer’s own app.'), { long: true });
          })}>{t('Open notes folder in Obsidian')}</Button>
          <Button variant="quiet" aria-label={t('Open folder: Notes folder')} onClick={() => post('/api/open', { what: 'folder' })}>{t('Open folder')}</Button>
          <Button id="change-folder" variant="quiet" aria-label={t('Change folder: Notes folder')} aria-expanded={open}
            onClick={() => vc.set({ open: true })}>{t('Change folder')}</Button>
        </>} />
      {open && <Change />}
      {d.temp && (
        <SettingsRow id="row-temp" state={<State s="warn" />} label={t('This notes folder is in a temporary folder')}
          detail={t('Windows can empty it at any time. Use Change folder to pick your real notes folder.')}
          actions={<Button variant={lead()} aria-label={t('Change folder: temporary notes folder')} onClick={() => vc.set({ open: true })}>{t('Change folder')}</Button>} />
      )}
      {reconnect && (
        <SettingsRow id="row-reconnect" state={<State s="warn" />} label={t('Your AI apps still use your old folder')}
          detail={t('Open Connect AI apps and click Apply to move them.')}
          actions={<Button variant={lead()} onClick={() => show('connect', true)}>{t('Open Connect AI apps')}</Button>} />
      )}
      <SettingsRow id="row-notes" label={t('Notes')} value={noteCount(d.notes ?? 0)}
        detail={tr('Last indexed {when}.', { when: <span title={d.last_index ?? undefined}>{d.last_index || t('not yet')}</span> })} />
      <SettingsRow id="row-snapshot" label={t('Snapshot')}
        detail={t('One page of your notes and the 3D brain that opens without Keepfold. Private items are never in it.')}
        actions={<Button onClick={exportSnapshot}>{t('Export snapshot')}</Button>} />
      <SettingsRow id="backups-row" label={t('Backups')}
        detail={<>
          <span className="block">{backupsLine(d)}</span>
          {rt && <span className="srow-sub" id="restore-test"><State s={rt[0] === 'PASS' ? 'ok' : 'warn'} word="" />{t('Last restore test: {result}', { result: rt[1] })}</span>}
        </>}
        actions={<>
          <Button onClick={() => job('/api/vault/backup', {})}>{t('Back up notes folder')}</Button>
          <Button onClick={() => job('/api/backup/verify', {})}>{t('Test the newest backup')}</Button>
        </>} />
      <SettingsRow id="row-health" label={t('Health')} detail={t('Checks that Keepfold and your notes folder are working, and finds common problems.')}
        actions={<Button onClick={() => job('/api/vault/doctor', {})}>{t('Check for problems')}</Button>} />
      <Feel />
    </Card>
  );
}

function History({ g }: { g: { enabled: boolean; private_browsing: boolean } }) {
  const [s, set] = useState(g);
  useEffect(() => set(g), [g.enabled, g.private_browsing]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = async (next: typeof s) => {
    const r = await post('/api/vault/git', { enabled: next.enabled, private_browsing: next.private_browsing });
    if (r === null) return false; // the error toast said why; the box goes back
    set(next);
    return true;
  };
  return (
    <Card title={t('History')} id="history">
      <SettingsRow id="g-on" label={t('Keep your notes folder’s history in git (lets you undo sessions; uses more disk as it grows)')}
        detail={t('On (the default): each session is saved as a git commit you can undo. Off: no new history is kept and undo is off; history already there is left as it is.')}
        check={{ checked: s.enabled, onChange: (v) => save({ ...s, enabled: v }) }} />
      <SettingsRow id="g-private" label={t('Include private browsing pages in git history')}
        detail={t('Off (the default): private browsing pages stay out of git. On: they are saved in the history with everything else, so undo covers them and deleting one later leaves a copy in old commits.')}
        check={{ checked: s.private_browsing, disabled: !s.enabled, onChange: (v) => save({ ...s, private_browsing: v }) }} />
    </Card>
  );
}

function Vault({ d }: { d: V }) {
  const { open } = useStore(vc);
  if (!d.ok && d.path && d.exists === false) { // a folder was chosen once and is not there now: say so, change nothing, offer the way out
    return (
      <>
        <Banner id="folder-missing" title={t('Your notes folder is missing')}
          actions={<><Button variant="primary" onClick={() => vc.set({ open: true })}>{t('Choose the folder')}</Button><Button onClick={() => loadSection('vault', true)}>{t('Check again')}</Button></>}>
          {tr('Keepfold looked in {path} and found nothing. Nothing was changed. The folder may have moved, or its drive may be unplugged.', { path: <b>{d.path}</b> })}
        </Banner>
        <Card title={t('Notes folder')} id="folder">
          <SettingsRow id="row-folder" state={<State s="bad" word={t('Not found')} />} label={t('Folder')}
            detail={<><span className="block path" data-user-content>{d.path}</span><span className="block">{t('Your notes live here as Markdown files.')}</span></>} />
          {open && <Change />}
        </Card>
      </>
    );
  }
  if (!d.ok) {
    return (
      <Card title={t('Notes folder')} id="folder">
        <SettingsRow id="row-none" label={t('No notes folder yet')} value={d.path || ''} detail={t('Set one up first.')}
          actions={<Button variant="primary" onClick={() => show('setup', true)}>{t('Open Setup')}</Button>} />
      </Card>
    );
  }
  return (
    <>
      <Folder d={d} />
      <History g={d.git || { enabled: true, private_browsing: false }} />
      <LastAction section="vault" />
    </>
  );
}

export const vaultScreen = (d: V) => <Vault d={d} />;
