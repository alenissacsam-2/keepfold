import { confirmRestart } from '../restartConfirm';
import { useEffect, useState } from 'react';
import { Panel, Button, CopyButton, ExtLink } from '../settings/ui';
import { HoldBtn, Row as SettingsRow } from '../kit';
import { job, post } from '../actions';
import { gone } from '../api';
import { confirmDialog, toast } from '../feedback';
import { t } from '../i18n';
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
    title: t('Close Keepfold programs?'), ok: t('Close them and update'),
    body: <><p className="soft">{r.note}</p><ul>{(r.busy ?? []).map(([pid, path]) => <li key={pid}>{t('{name} (pid {pid})', { name: String(path).split(/[\\/]/).pop(), pid: String(pid) })}</li>)}</ul></>,
    run: () => job('/api/update/apply', { close: (r.busy ?? []).map(([pid]) => pid) }),
  });
}

onJobEnd.push((j) => {
  const r = (j.result || {}) as R & { removed?: boolean; steps_failed?: boolean };
  if (j.section === 'update') {
    upd.set({ j });
    if (r.busy) closePrograms(r);
    if (r.launched) gone(t('Keepfold is closing to install the update. It reopens by itself when it is done; you can close this tab.'));
  } else if (j.section === 'uninstall' && j.result) {
    const apps = r.steps_failed ? ' ' + t('Some AI apps could not be changed; check their settings.') : '';
    if (r.removed) gone(t('Keepfold was removed. Your notes folder and your Keepfold settings are kept.') + apps);
    else toast.error((r.note ?? '') + apps);
  }
});

const Cmd = ({ c }: { c: string }) => (
  <div className="st-code"><code>{c}</code><CopyButton text={() => c} fail={t('Copy failed; select the command and copy it.')} /></div>
);

export default function Updates({ u, current, onNews }: { u: U; current: News | null; onNews: () => void }) {
  const j = useStore(upd).j;
  const r = j?.result as R | null | undefined;
  const [auto, setAuto] = useState(u.auto !== false);
  useEffect(() => setAuto(u.auto !== false), [u.auto]);
  const say = auto ? t('checked every 6 hours, installed only when you click') : t('checked only when you click');
  const notes = (url?: string) => <ExtLink href={url}>{t('Release notes')}</ExtLink>;
  const rows: React.ReactNode[] = [];
  if (j?.error) rows.push(<SettingsRow key="r" label={t('That did not work')} detail={j.error} />);
  else if (r?.cancelled) rows.push(<SettingsRow key="r" label={t('Cancelled')} detail={t('Nothing was installed; update again any time.')} />);
  else if (r?.waiting) rows.push(<SettingsRow key="r" label={t('Keepfold {version} is available', { version: r.latest })} detail={t('The Mac and Linux files are attached about half an hour after a release. Check again soon.')} actions={notes(r.notes_url)} />);
  else if (r && !r.newer) rows.push(<SettingsRow key="r" label={t('You have the latest version')} value={r.latest} />);
  else if (r?.download_url) rows.push(<SettingsRow key="r" label={t('Install the update yourself')} detail={r.note} actions={<ExtLink href={r.download_url}>{t('Open the release page')}</ExtLink>} />);
  else if (r) {
    const mb = r.size ? ' ' + t('(about {mb} MB)', { mb: String(Math.max(1, Math.round(r.size / 2 ** 20))) }) : ''; // unknown when the API was busy
    const text = r.mode === 'app'
      ? t('Keepfold will download the update{size}, swap it in and reopen. The version you have now is kept, in case you need it back. AI apps connected to Keepfold may need a restart.', { size: mb })
      : t('Keepfold will download the update{size}, close, and reopen when it\'s done. AI apps connected to Keepfold may need a restart.', { size: mb });
    rows.push(
      <SettingsRow key="r" label={t('Keepfold {version} is available', { version: r.latest })} detail={r.command ? t('Run this in a terminal to update:') : undefined}
        actions={<>
          {notes(r.notes_url)}
          {(r.mode === 'installer' || r.mode === 'app') && (
            <Button variant="primary" onClick={() => confirmDialog({ title: t('Update Keepfold?'), ok: t('Update now'), body: <p className="soft">{text}</p>, run: () => job('/api/update/apply', {}) })}>{t('Update now')}</Button>
          )}
        </>} />,
    );
    if (r.command) rows.push(<Cmd key="c" c={r.command} />);
  } else if (u.ready) { // found and prepared by the app's own check
    const rd = u.ready;
    rows.push(
      <SettingsRow key="r" label={t('Keepfold {version} is ready', { version: rd.version })} detail={rd.command ? t('Run this in a terminal to update:') : t('Downloaded and checked. Keepfold closes, installs it and reopens.')}
        actions={<>{notes(rd.notes_url)}{!rd.command && <Button variant="primary" onClick={() => confirmRestart(() => job('/api/update/apply', {}))}>{t('Restart to update')}</Button>}</>} />,
    );
    if (rd.command) rows.push(<Cmd key="c" c={rd.command} />);
  }
  const back = u.previous;
  const backText = t('Reinstalls the version you had before the last update. Notes the newer version changed open read-only until you restore the backup made before it.');
  return (
    <Panel title={t('Updates')} id="updates" note={say}>
      <SettingsRow
        id="version-row" label="Keepfold" value={<span className="kr-big">{u.current}</span>}
        actions={<>
          {current && <Button variant="quiet" onClick={onNews}>{t('What’s new')}</Button>}
          <Button onClick={() => { upd.set({ j: null }); return job('/api/update/check', {}); }}>{t('Check for updates')}</Button>
        </>} />
      {rows}
      {back && (
        <SettingsRow id="go-back" label={t('Go back to Keepfold {version}', { version: back })} detail={backText}
          actions={<Button onClick={() => confirmDialog({
            title: t('Go back to Keepfold {version}?', { version: back }), ok: t('Go back'), body: <p>{backText}</p>, cancelFirst: true,
            // the app quits: the returned note goes in the gone banner; an UpdateError is post()'s error toast
            run: async () => { const d = await post<{ note?: string }>('/api/update/back', {}); if (d) gone(d.note); },
          })}>{t('Go back…')}</Button>} />
      )}
      <SettingsRow
        id="update-check" label={t('Check for updates automatically')}
        detail={t('Asks GitHub for a new version a minute after the app starts and every 6 hours. Nothing is installed until you click.')}
        check={{ switch: true, checked: auto, onChange: async (v) => {
          const s = await post<{ enabled?: boolean }>('/api/app/update-check', { enabled: v });
          if (!s) return false;
          setAuto(typeof s.enabled === 'boolean' ? s.enabled : v);
          return true;
        } }} />
      {u.mode === 'app' && ( // the Mac and Linux app only; Windows keeps Apps and features
        <div className="pad">
          <HoldBtn onHold={() => void job('/api/app/uninstall', {})} onOpen={() => confirmDialog({
            title: t('Uninstall Keepfold?'), ok: t('Uninstall'), cancelFirst: true,
            body: <><p className="soft">{t('Keepfold is removed from every AI app it is connected to, stops starting at login, and the app itself is removed.')}</p><p className="soft">{t('Your notes folder and your Keepfold settings are kept.')}</p></>,
            run: () => job('/api/app/uninstall', {}),
          })}>{t('Hold to uninstall Keepfold')}</HoldBtn>
        </div>
      )}
    </Panel>
  );
}
