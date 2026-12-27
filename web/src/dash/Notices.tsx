import { confirmRestart } from '../restartConfirm';
import { CircleAlert, Download } from 'lucide-react';
import { Btn, Icon, Pill } from '../kit';
import { PrivateLock } from '../shell/Privacy';
import { t } from '../i18n';
import Tip from '../Tip';
import { useStore } from '../store';
import { MON } from './home/model';
import { LIVE } from './mode';
import { route } from './route';
import { applyUpdate, dash, pollNow, setPrivate, warmed } from './store';

const fmtDay = (s: string) => (/^\d{4}-\d\d-\d\d$/.test(s) ? `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1]}` : s);

/** The dashboard's private switch (live): private items show or hide. An icon chip beside the privacy pill; `compact` is the
 *  toolbar size (the Brain's toolbar can place it). */
export function PrivateToggle({ compact, eye }: { compact?: boolean; eye?: boolean }) {
  const { priv, switching } = useStore(dash);
  if (!LIVE) return null;
  return <PrivateLock on={priv} busy={switching} compact={compact} eye={eye} onToggle={() => void setPrivate(!priv)} />;
}

/** Installer mode: a button that restarts into the prepared update; any other mode: "How to update", a link to Status, where Updates shows the command.
 *  It sits in the page head's pill row (Shell `headExtra`), so it never pushes the page down; the Brain, which has no head, keeps it in its floating notice.
 *  On a phone the label hides (a tooltip and the accessible name keep it). */
export function UpdateChip() {
  const u = useStore(dash).update;
  if (!LIVE || !u) return null;
  const installer = u.mode === 'installer';
  const label = installer ? t('Restart to update') : t('How to update');
  const title = installer ? t('Restart to update: Keepfold {version} is ready', { version: u.version }) : t('How to update: Keepfold {version} is ready. Status shows the command.', { version: u.version });
  const body = <><Icon icon={Download} size={16} /><span className="ks-update-label">{label}</span></>;
  return (
    <Tip label={title} side="bottom">
      {installer ? <Btn sm className="ks-update" onClick={() => confirmRestart(applyUpdate)}>{body}</Btn> : <Btn sm className="ks-update" href="#settings/status">{body}</Btn>}
    </Tip>
  );
}

/** The notice row above a page: what the data is (loading, old, a snapshot) and the one action that fixes it. It draws nothing
 *  when everything is fine. `inline` is the copy in the Brain List's filter row, where the page's own row is a flow item instead of a float
 *  over the table (it has no id: the page's own copy keeps #notices). */
export default function Notices({ inline }: { inline?: boolean }) {
  const { home, stale, update, indexing } = useStore(dash);
  const onBrain = useStore(route).current === 'brain'; // the other pages carry the update chip in their head
  const hm = (home?.as_of ?? '').slice(11, 16);
  let text = '';
  if (!home) text = stale === 'key' ? t('Open Keepfold from the tray or Start menu.') : (warmed() ? t('Loading your notes') : t('Loading your notes (up to a minute after Keepfold starts)'));
  else if (LIVE && stale) text = stale === 'key' ? t('Open Keepfold from the tray or Start menu.') : t('Keepfold is not answering. Your view is from {time}.', { time: hm });
  else if (LIVE && indexing) text = t('Indexing {done} of {total} notes', { done: indexing.done.toLocaleString(), total: indexing.total.toLocaleString() }); // the page works meanwhile
  else if (!LIVE && home.as_of && Date.now() - Date.parse(home.as_of) > 12 * 36e5) text = t('A snapshot from {day}. Open Keepfold for the live view.', { day: fmtDay(home.day || home.as_of.slice(0, 10)) });
  const retry = LIVE && stale === 'down';
  const upd = LIVE && !!update && onBrain;
  if (!text && !upd && !(home && !LIVE)) return null;
  const day = home ? fmtDay(home.day || (home.as_of ?? '').slice(0, 10)) : '';
  const built = t('Built {day} {year}, {time}', { day, year: (home?.as_of ?? '').slice(0, 4), time: hm }); // the Tip popup is hover-only; the sr-only copy names the build time for keyboard and screen-reader users
  return (
    <div className="ks-notice" {...(inline ? { 'data-inline': '' } : { id: 'notices' })}>
      {text && <p className="k-pill ks-state" role="status"><Icon icon={CircleAlert} size={15} /><Tip label={text} side="bottom"><span tabIndex={0}>{text}</span></Tip></p>}
      {retry && <Btn sm onClick={() => void pollNow()}>{t('Try again')}</Btn>}
      {home && !LIVE && hm && <Tip label={built} side="bottom"><Pill className="ks-asof" tabIndex={0}>{t('As of')} {hm}<span className="visually-hidden">{built}</span></Pill></Tip>}
      {onBrain && <UpdateChip />}
    </div>
  );
}
