import { useEffect, useRef, useState } from 'react';
import { State } from '../Board';
import { Banner, Card } from './card';
import Button from '../Button';
import SettingsRow from '../SettingsRow';
import { job, post } from '../actions';
import { download } from '../api';
import { savePulse, toast } from '../feedback';
import { useReduced } from '../hooks';
import { LastAction } from '../lastaction';
import { onJobEnd, poll } from '../job';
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

const RECONNECT = 'Your AI apps still use your old folder. Open Connect AI apps and click Apply to move them.';
const VAULT_HELP = 'Keepfold adds its own folders and a git history there, and never changes notes you already have. Obsidian can open it too. Your current notes folder stays where it is.';
const TEST = 'Testing the newest backup';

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
    if (r.reconnect) toast(`Keepfold now uses ${r.vault}. ${RECONNECT}`, { long: true, action: ['Open Connect AI apps', () => show('connect', true)] });
    else toast.ok(`Keepfold now uses ${r.vault}.`);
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
    toast.ok('Snapshot saved to your downloads.');
  } catch (e) { toast.error((e as Error).message); }
}

function Change() {
  const text = useStore(vc).text;
  const ref = useRef<HTMLInputElement>(null);
  const still = useReduced();
  useEffect(() => { const t = setTimeout(() => ref.current?.focus(), 0); return () => clearTimeout(t); }, []);
  return (
    <div className={'field' + (still ? '' : ' unfold')} id="vault-change"
      onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); closeChange(); } }}>
      <label htmlFor="vault-change-path">Use another folder for your notes</label>
      <div className="inline">
        <input ref={ref} type="text" id="vault-change-path" value={text} placeholder="C:\Notes\MyNotes" spellCheck={false}
          aria-label="Use another folder for your notes"
          onChange={(e) => vc.set({ text: e.target.value })}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && text.trim()) { e.preventDefault(); e.currentTarget.closest('.field')?.querySelector<HTMLButtonElement>('.btn-primary')?.click(); }
          }} />
        <Button variant="primary" disabled={!text.trim()} onClick={() => job('/api/setup/vault', { path: text.trim() })}>Use this folder</Button>
        <Button variant="quiet" onClick={closeChange}>Cancel</Button>
      </div>
      <p className="help">{VAULT_HELP}</p>
    </div>
  );
}

// the Backups row's line: the zips live outside the vault (D7 §6); backup_folder is null when backup.folder points inside it
function backupsLine(d: V) {
  if (!d.backup_folder) return 'backup.folder in config.yaml points inside your notes folder; pick a folder outside it';
  if (!d.backups) return `No backup yet; they go to ${d.backup_folder}`;
  return `${d.backups} backup${d.backups === 1 ? '' : 's'}, the last on ${d.last_backup}, in ${d.backup_folder}`;
}

const noteCount = (n: number) => `${Number(n).toLocaleString('en-US')} note${Number(n) === 1 ? '' : 's'}`;

function Folder({ d }: { d: V }) {
  const { open, reconnect } = useStore(vc);
  // at most one primary on the board: the first warning's fix
  let first = true;
  const lead = () => (first ? ((first = false), 'primary' as const) : 'secondary' as const);
  const rt = d.restore_test;
  return (
    <Card title="Notes folder" id="folder">
      <SettingsRow id="row-folder" label="Folder"
        detail={<><span className="block path">{d.path}</span><span className="block">Your notes live here as Markdown files.</span></>}
        actions={<>
          <Button onClick={() => post('/api/open', { what: 'vault' }).then((r: { obsidian?: boolean } | null) => {
            if (r && r.obsidian === false) toast('Obsidian is not installed, so it opened with this computer’s own app.', { long: true });
          })}>Open notes folder in Obsidian</Button>
          <Button variant="quiet" aria-label="Open folder: Notes folder" onClick={() => post('/api/open', { what: 'folder' })}>Open folder</Button>
          <Button id="change-folder" variant="quiet" aria-label="Change folder: Notes folder" aria-expanded={open}
            onClick={() => vc.set({ open: true })}>Change folder</Button>
        </>} />
      {open && <Change />}
      {d.temp && (
        <SettingsRow id="row-temp" state={<State s="warn" />} label="This notes folder is in a temporary folder"
          detail="Windows can empty it at any time. Use Change folder to pick your real notes folder."
          actions={<Button variant={lead()} aria-label="Change folder: temporary notes folder" onClick={() => vc.set({ open: true })}>Change folder</Button>} />
      )}
      {reconnect && (
        <SettingsRow id="row-reconnect" state={<State s="warn" />} label="Your AI apps still use your old folder"
          detail="Open Connect AI apps and click Apply to move them."
          actions={<Button variant={lead()} onClick={() => show('connect', true)}>Open Connect AI apps</Button>} />
      )}
      <SettingsRow id="row-notes" label="Notes" value={noteCount(d.notes ?? 0)}
        detail={<>Last indexed <span title={d.last_index ?? undefined}>{d.last_index || 'not yet'}</span>.</>} />
      <SettingsRow id="row-snapshot" label="Snapshot"
        detail="One page of your notes and the 3D brain that opens without Keepfold. Private items are never in it."
        actions={<Button onClick={exportSnapshot}>Export snapshot</Button>} />
      <SettingsRow id="backups-row" label="Backups"
        detail={<>
          <span className="block">{backupsLine(d)}</span>
          {rt && <span className="srow-sub" id="restore-test"><State s={rt[0] === 'PASS' ? 'ok' : 'warn'} word="" />{`Last restore test: ${rt[1]}`}</span>}
        </>}
        actions={<>
          <Button onClick={() => job('/api/vault/backup', {})}>Back up notes folder</Button>
          <Button onClick={() => job('/api/backup/verify', {})}>Test the newest backup</Button>
        </>} />
      <SettingsRow id="row-health" label="Health" detail="Checks that Keepfold and your notes folder are working, and finds common problems."
        actions={<Button onClick={() => job('/api/vault/doctor', {})}>Check for problems</Button>} />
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
    <Card title="History" id="history">
      <SettingsRow id="g-on" label="Keep your notes folder’s history in git (lets you undo sessions; uses more disk as it grows)"
        detail="On (the default): each session is saved as a git commit you can undo. Off: no new history is kept and undo is off; history already there is left as it is."
        check={{ checked: s.enabled, onChange: (v) => save({ ...s, enabled: v }) }} />
      <SettingsRow id="g-private" label="Include private browsing pages in git history"
        detail="Off (the default): private browsing pages stay out of git. On: they are saved in the history with everything else, so undo covers them and deleting one later leaves a copy in old commits."
        check={{ checked: s.private_browsing, disabled: !s.enabled, onChange: (v) => save({ ...s, private_browsing: v }) }} />
    </Card>
  );
}

function Vault({ d }: { d: V }) {
  const { open } = useStore(vc);
  if (!d.ok && d.path && d.exists === false) { // a folder was chosen once and is not there now: say so, change nothing, offer the way out
    return (
      <>
        <Banner id="folder-missing" title="Your notes folder is missing"
          actions={<><Button variant="primary" onClick={() => vc.set({ open: true })}>Choose the folder</Button><Button onClick={() => loadSection('vault', true)}>Check again</Button></>}>
          Keepfold looked in <b>{d.path}</b> and found nothing. Nothing was changed. The folder may have moved, or its drive may be unplugged.
        </Banner>
        <Card title="Notes folder" id="folder">
          <SettingsRow id="row-folder" state={<State s="bad" word="Not found" />} label="Folder"
            detail={<><span className="block path">{d.path}</span><span className="block">Your notes live here as Markdown files.</span></>} />
          {open && <Change />}
        </Card>
      </>
    );
  }
  if (!d.ok) {
    return (
      <Card title="Notes folder" id="folder">
        <SettingsRow id="row-none" label="No notes folder yet" value={d.path || ''} detail="Set one up first."
          actions={<Button variant="primary" onClick={() => show('setup', true)}>Open Setup</Button>} />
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
