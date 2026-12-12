import { useEffect, useState } from 'react';
import { Board } from '../Board';
import Button from '../Button';
import CopyButton from '../CopyButton';
import ExtLink from '../ExtLink';
import SettingsRow from '../SettingsRow';
import { job, post } from '../actions';
import { gone } from '../api';
import { confirmDialog, toast } from '../feedback';
import { onJobEnd, type Job } from '../job';
import { createStore, useStore } from '../store';
import type { News } from './news';

/* The Updates board. The last update job (`upd`) lives above the screen, as app.js's `upd`, so a check
   that ends while another section shows is still here when Status is. */
export type U = { current: string; mode: string; ready?: { version: string; command?: string; notes_url?: string } | null; auto?: boolean; previous?: string | null };
type R = {
  latest: string; newer?: boolean; waiting?: boolean; cancelled?: boolean; notes_url?: string; mode?: string; size?: number;
  command?: string; download_url?: string; note?: string; busy?: [number, string][]; launched?: boolean;
};
const upd = createStore({ j: null as Job | null });

function closePrograms(r: R) {
  confirmDialog({
    title: 'Close Keepfold programs?', ok: 'Close them and update',
    body: <><p className="soft">{r.note}</p><ul>{(r.busy ?? []).map(([pid, path]) => <li key={pid}>{`${String(path).split(/[\\/]/).pop()} (pid ${pid})`}</li>)}</ul></>,
    run: () => job('/api/update/apply', { close: (r.busy ?? []).map(([pid]) => pid) }),
  });
}

onJobEnd.push((j) => {
  const r = (j.result || {}) as R & { removed?: boolean; steps_failed?: boolean };
  if (j.section === 'update') {
    upd.set({ j });
    if (r.busy) closePrograms(r);
    if (r.launched) gone('Keepfold is closing to install the update. It reopens by itself when it is done; you can close this tab.');
  } else if (j.section === 'uninstall' && j.result) {
    const apps = r.steps_failed ? ' Some AI apps could not be changed; check their settings.' : '';
    if (r.removed) gone(`Keepfold was removed. Your notes folder and your Keepfold settings are kept.${apps}`);
    else toast.error((r.note ?? '') + apps);
  }
});

const Cmd = ({ c }: { c: string }) => (
  <div className="cmd inset"><code>{c}</code><CopyButton text={() => c} fail="Copy failed; select the command and copy it." /></div>
);

export default function Updates({ u, current, onNews }: { u: U; current: News | null; onNews: () => void }) {
  const j = useStore(upd).j;
  const r = j?.result as R | null | undefined;
  const [auto, setAuto] = useState(u.auto !== false);
  useEffect(() => setAuto(u.auto !== false), [u.auto]);
  const say = auto ? 'checked every 6 hours, installed only when you click' : 'checked only when you click';
  const notes = (url?: string) => <ExtLink href={url}>Release notes</ExtLink>;
  const rows: React.ReactNode[] = [];
  if (j?.error) rows.push(<SettingsRow key="r" label="That did not work" detail={j.error} />);
  else if (r?.cancelled) rows.push(<SettingsRow key="r" label="Cancelled" detail="Nothing was installed; update again any time." />);
  else if (r?.waiting) rows.push(<SettingsRow key="r" label={`Keepfold ${r.latest} is available`} detail="The Mac and Linux files are attached about half an hour after a release. Check again soon." actions={notes(r.notes_url)} />);
  else if (r && !r.newer) rows.push(<SettingsRow key="r" label="You have the latest version" value={r.latest} />);
  else if (r?.download_url) rows.push(<SettingsRow key="r" label="Install the update yourself" detail={r.note} actions={<ExtLink href={r.download_url}>Open the release page</ExtLink>} />);
  else if (r) {
    const mb = r.size ? ` (about ${Math.max(1, Math.round(r.size / 2 ** 20))} MB)` : ''; // unknown when the API was busy
    const text = r.mode === 'app'
      ? `Keepfold will download the update${mb}, swap it in and reopen. The version you have now is kept, in case you need it back. AI apps connected to Keepfold may need a restart.`
      : `Keepfold will download the update${mb}, close, and reopen when it's done. AI apps connected to Keepfold may need a restart.`;
    rows.push(
      <SettingsRow key="r" label={`Keepfold ${r.latest} is available`} detail={r.command ? 'Run this in a terminal to update:' : undefined}
        actions={<>
          {notes(r.notes_url)}
          {(r.mode === 'installer' || r.mode === 'app') && (
            <Button variant="primary" onClick={() => confirmDialog({ title: 'Update Keepfold?', ok: 'Update now', body: <p className="soft">{text}</p>, run: () => job('/api/update/apply', {}) })}>Update now</Button>
          )}
        </>} />,
    );
    if (r.command) rows.push(<Cmd key="c" c={r.command} />);
  } else if (u.ready) { // found and prepared by the app's own check
    const rd = u.ready;
    rows.push(
      <SettingsRow key="r" label={`Keepfold ${rd.version} is ready`} detail={rd.command ? 'Run this in a terminal to update:' : 'Downloaded and checked. Keepfold closes, installs it and reopens.'}
        actions={<>{notes(rd.notes_url)}{!rd.command && <Button variant="primary" onClick={() => job('/api/update/apply', {})}>Restart to update</Button>}</>} />,
    );
    if (rd.command) rows.push(<Cmd key="c" c={rd.command} />);
  }
  const back = u.previous;
  const backText = 'Reinstalls the version you had before the last update. Notes the newer version changed open read-only until you restore the backup made before it.';
  return (
    <Board title="Updates" id="updates" note={say}>
      <SettingsRow
        id="version-row" label="Keepfold" value={<span className="srow-big">{u.current}</span>}
        actions={<>
          {current && <Button variant="quiet" onClick={onNews}>What’s new</Button>}
          <Button onClick={() => { upd.set({ j: null }); return job('/api/update/check', {}); }}>Check for updates</Button>
        </>} />
      {rows}
      {back && (
        <SettingsRow id="go-back" label={`Go back to Keepfold ${back}`} detail={backText}
          actions={<Button onClick={() => confirmDialog({
            title: `Go back to Keepfold ${back}?`, ok: 'Go back', body: <p>{backText}</p>, cancelFirst: true,
            // the app quits: the returned note goes in the gone banner; an UpdateError is post()'s error toast
            run: async () => { const d = await post<{ note?: string }>('/api/update/back', {}); if (d) gone(d.note); },
          })}>Go back…</Button>} />
      )}
      <SettingsRow
        id="update-check" label="Check for updates automatically"
        detail="Asks GitHub for a new version a minute after the app starts and every 6 hours. Nothing is installed until you click."
        check={{ checked: auto, onChange: async (v) => {
          const s = await post<{ enabled?: boolean }>('/api/app/update-check', { enabled: v });
          if (!s) return false;
          setAuto(typeof s.enabled === 'boolean' ? s.enabled : v);
          return true;
        } }} />
      {u.mode === 'app' && ( // the Mac and Linux app only; Windows keeps Apps and features
        <div className="pad">
          <Button onClick={() => confirmDialog({
            title: 'Uninstall Keepfold?', ok: 'Uninstall', hold: true,
            body: <><p className="soft">Keepfold is removed from every AI app it is connected to, stops starting at login, and the app itself is removed.</p><p className="soft">Your notes folder and your Keepfold settings are kept.</p></>,
            run: () => job('/api/app/uninstall', {}),
          })}>Uninstall Keepfold…</Button>
        </div>
      )}
    </Board>
  );
}
