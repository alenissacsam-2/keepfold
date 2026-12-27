import { useEffect, useRef, useState } from 'react';
import { Input, State, Row as SettingsRow, Unfold } from '../kit';
import { Banner, Panel, Button } from '../settings/ui';
import { StartButton } from '../StartButton';
import { job, post } from '../actions';
import { download } from '../api';
import { savePulse, toast } from '../feedback';
import { t, tn, tr } from '../i18n';
import { LastAction } from '../lastaction';
import { onJobEnd, poll } from '../job';
import { loadSection } from '../lifecycle';
import { route, show } from '../route';
import { createStore, useStore } from '../store';

/* R13 Dashboard and notes folder (INVENTORY R13, S-3, G13): the Notes folder board (Folder with its
   inline Change folder field, the temp and reconnect warnings, Notes, Snapshot, Backups with
   "Test the newest backup", Health) and the History board. Rows are SettingsRow. */
type V = {
  path?: string | null; ok?: boolean; temp?: boolean; notes?: number; last_index?: string | null; indexing?: { done: number; total: number } | null; backups?: number;
  exists?: boolean; last_backup?: string | null; backup_folder?: string | null; restore_test?: [string, string] | null;
  git?: { enabled: boolean; private_browsing: boolean };
  rooms?: { on: boolean; left?: number; undo?: boolean } | null;
};
// the dry run of the move into room folders (counts only): shown to confirm before anything moves
type Plan = { folders: number; pages: number; links: number; clashes: number; mb: number; free_mb: number };

const RECONNECT = t('Your AI apps still use your old folder. Open Connect AI apps and click Apply to move them.');
const VAULT_HELP = t('Keepfold adds its own folders and a git history there, and never changes notes you already have. Obsidian can open it too. Your current notes folder stays where it is.');
const TEST = 'Testing the newest backup'; // the server's job name, compared, never shown

// the change-folder field's state lives above the screen (app.js vaultChange): it survives a redraw
const vc = createStore({ open: false, text: '', reconnect: false });
const rooms = createStore<{ plan: Plan | null }>({ plan: null });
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
  } else if (j.name === 'Checking the room folders') rooms.set({ plan: j.result as unknown as Plan }); // server.rooms_plan's job
  else if (j.name === 'Moving to room folders') toast.ok(t('Your notes are in room folders. Undo is under Room folders.'));
  else if (j.name === 'Moving back to kind folders') toast.ok(t('Your notes are back in one folder for each kind.'));
  else if (j.section === 'connect') vc.set({ reconnect: false });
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
  useEffect(() => { const h = setTimeout(() => ref.current?.focus(), 0); return () => clearTimeout(h); }, []);
  return (
    <Unfold>
      <div className="st-change" id="vault-change"
        onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); closeChange(); } }}>
        <label htmlFor="vault-change-path">{t('Use another folder for your notes')}</label>
        <div className="inline">
          <Input ref={ref} type="text" id="vault-change-path" className="st-in wide" value={text} placeholder="C:\Notes\MyNotes" spellCheck={false}
            aria-label={t('Use another folder for your notes')}
            onChange={(e) => vc.set({ text: e.target.value })}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && text.trim()) { e.preventDefault(); e.currentTarget.closest('#vault-change')?.querySelector<HTMLButtonElement>('.k-btn[data-variant=primary]')?.click(); }
            }} />
          <Button variant="primary" disabled={!text.trim()} onClick={() => job('/api/setup/vault', { path: text.trim() })}>{t('Use this folder')}</Button>
          <Button variant="quiet" onClick={closeChange}>{t('Cancel')}</Button>
        </div>
        <p className="help">{VAULT_HELP}</p>
      </div>
    </Unfold>
  );
}

// the Backups row's line: the zips live outside the vault (D7 §6); backup_folder is null when backup.folder points inside it
function backupsLine(d: V) {
  if (!d.backup_folder) return t('backup.folder in config.yaml points inside your notes folder; pick a folder outside it');
  if (!d.backups) return t('No backup yet; they go to {folder}', { folder: d.backup_folder });
  return tn(d.backups, '{n} backup, the last on {date}, in {folder}', '{n} backups, the last on {date}, in {folder}', { date: d.last_backup, folder: d.backup_folder });
}

const noteCount = (n: number) => tn(Number(n), '{n} note', '{n} notes');

// Room folders row: asks first (the dry run), moves only on "Move now", offers Undo after
function Rooms({ r }: { r: NonNullable<V['rooms']> }) {
  const { plan } = useStore(rooms);
  const left = r.left ?? 0;
  const ask = () => job('/api/vault/rooms/plan', {});
  const cancel = () => { rooms.set({ plan: null }); setTimeout(() => document.getElementById('rooms-ask')?.focus(), 0); };
  return (
    <>
      {!r.on && (
        <SettingsRow id="row-rooms" label={t('Room folders')}
          detail={t('Your notes sit in one folder for each kind. Room folders gather them by purpose: you, goals, projects, knowledge, people and episodes. Note names and links stay the same, and you can undo it.')}
          actions={<Button id="rooms-ask" onClick={ask}>{t('Move to room folders')}</Button>} />
      )}
      {r.on && left > 0 && (
        <SettingsRow id="row-rooms" state={<State s="warn" />} label={t('Room folders')}
          detail={tn(left, '{n} note is still in an old folder, probably from another device. Moving again puts it in its room.', '{n} notes are still in old folders, probably from another device. Moving again puts them in their rooms.')}
          actions={<Button id="rooms-ask" variant="primary" onClick={ask}>{t('Move to room folders')}</Button>} />
      )}
      {r.on && left === 0 && (
        <SettingsRow id="row-rooms" label={t('Room folders')} detail={t('Your notes are in room folders.')}
          actions={r.undo ? <Button variant="quiet" onClick={() => job('/api/vault/rooms/move', { undo: true })}>{t('Undo the move')}</Button> : undefined} />
      )}
      {plan && (
        <Unfold>
          <div className="st-change" id="rooms-confirm" role="group" aria-label={t('Move your notes into room folders?')}
            onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); cancel(); } }}>
            <p>{t('Move your notes into room folders?')}</p>
            <p className="help">{tn(plan.pages, '{n} note in {folders} folders will move.', '{n} notes in {folders} folders will move.', { folders: plan.folders })} {t('Keepfold backs up your notes first ({mb} MB used, {free} MB free). Close Obsidian before you start.', { mb: plan.mb, free: plan.free_mb })}</p>
            {plan.clashes > 0 && <p className="help">{tn(plan.clashes, '{n} file is in both an old and a new folder. Keepfold leaves it where it is if the two differ.', '{n} files are in both an old and a new folder. Keepfold leaves them where they are if the two differ.')}</p>}
            <div className="inline">
              <Button variant="primary" onClick={() => { rooms.set({ plan: null }); void job('/api/vault/rooms/move', { undo: false }); }}>{t('Move now')}</Button>
              <Button variant="quiet" onClick={cancel}>{t('Cancel')}</Button>
            </div>
          </div>
        </Unfold>
      )}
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
    <Panel title={t('Notes folder')} id="folder">
      <SettingsRow id="row-folder" label={t('Folder')}
        detail={<><span className="block path" data-user-content>{d.path}</span><span className="block">{t('Your notes live here as Markdown files.')}</span></>}
        actions={<>
          <Button onClick={() => post('/api/open', { what: 'vault' }).then((r: { obsidian?: boolean } | null) => {
            if (r && r.obsidian === false) toast(t('Obsidian is not installed, so it opened with this computer’s own app.'), { long: true });
          })}>{t('Open notes folder in Obsidian')}</Button>
          <Button variant="quiet" data-flush="narrow" aria-label={t('Open folder: Notes folder')} onClick={() => post('/api/open', { what: 'folder' })}>{t('Open folder')}</Button>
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
        detail={d.indexing ? t('Indexing {done} of {total} notes', { done: d.indexing.done.toLocaleString(), total: d.indexing.total.toLocaleString() }) : d.last_index ? tr('Last indexed {when}.', { when: <span title={d.last_index}>{d.last_index}</span> }) : t('Not indexed yet.')} />
      <SettingsRow id="row-snapshot" label={t('Snapshot')}
        detail={t('One page of your notes and the 3D brain that opens without Keepfold. Private items are never in it.')}
        actions={<Button onClick={exportSnapshot}>{t('Export snapshot')}</Button>} />
      <SettingsRow id="backups-row" label={t('Backups')}
        detail={<>
          <span className="block">{backupsLine(d)}</span>
          {rt && <span className="hrow-sub" id="restore-test"><State s={rt[0] === 'PASS' ? 'ok' : 'warn'} word="" />{t('Last restore test: {result}', { result: rt[1] })}</span>}
        </>}
        actions={<>
          <StartButton onClick={() => job('/api/vault/backup', {})}>{t('Back up notes folder')}</StartButton>
          <StartButton onClick={() => job('/api/backup/verify', {})}>{t('Test the newest backup')}</StartButton>
        </>} />
      {d.rooms && <Rooms r={d.rooms} />}
      <SettingsRow id="row-health" label={t('Health')} detail={t('Checks that Keepfold and your notes folder are working, and finds common problems.')}
        actions={<Button onClick={() => job('/api/vault/doctor', {})}>{t('Check for problems')}</Button>} />
    </Panel>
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
    <Panel title={t('History')} id="history">
      <SettingsRow id="g-on" label={t('Keep your notes folder’s history in git (lets you undo sessions; uses more disk as it grows)')}
        detail={t('On (the default): each session is saved as a git commit you can undo. Off: no new history is kept and undo is off; history already there is left as it is.')}
        check={{ switch: true, checked: s.enabled, onChange: (v) => save({ ...s, enabled: v }) }} />
      <SettingsRow id="g-private" label={t('Include private browsing pages in git history')}
        detail={t('Off (the default): private browsing pages stay out of git. On: they are saved in the history with everything else, so undo covers them and deleting one later leaves a copy in old commits.')}
        check={{ switch: true, checked: s.private_browsing, disabled: !s.enabled, onChange: (v) => save({ ...s, private_browsing: v }) }} />
    </Panel>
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
        <Panel title={t('Notes folder')} id="folder">
          <SettingsRow id="row-folder" state={<State s="bad" word={t('Not found')} />} label={t('Folder')}
            detail={<><span className="block path" data-user-content>{d.path}</span><span className="block">{t('Your notes live here as Markdown files.')}</span></>} />
          {open && <Change />}
        </Panel>
      </>
    );
  }
  if (!d.ok) {
    return (
      <Panel title={t('Notes folder')} id="folder">
        <SettingsRow id="row-none" label={t('No notes folder yet')} value={d.path || ''} detail={t('Set one up first.')}
          actions={<Button variant="primary" onClick={() => show('setup', true)}>{t('Open Setup')}</Button>} />
      </Panel>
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
