import { CircleAlert, Download } from 'lucide-react';
import { Btn, Icon, Pill } from '../kit';
import { PrivateLock } from '../shell/Privacy';
import { t } from '../i18n';
import Tip from '../Tip';
import { useStore } from '../store';
import { MON } from './home/model';
import { LIVE } from './mode';
import { applyUpdate, dash, pollNow, setPrivate, warmed } from './store';

const fmtDay = (s: string) => (/^\d{4}-\d\d-\d\d$/.test(s) ? `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1]}` : s);

/** The dashboard's private switch (live): private items show or hide. An icon chip beside the privacy pill; `compact` is the
 *  toolbar size (the Brain's toolbar can place it). */
export function PrivateToggle({ compact }: { compact?: boolean }) {
  const { priv, switching } = useStore(dash);
  if (!LIVE) return null;
  return <PrivateLock on={priv} busy={switching} compact={compact} onToggle={() => void setPrivate(!priv)} />;
}

// Installer mode: a button that restarts into the prepared update; any other mode: a link to Status, where Updates shows the command.
function UpdateChip() {
  const u = useStore(dash).update;
  if (!LIVE || !u) return null;
  const installer = u.mode === 'installer';
  const title = installer ? t('Restart to update: Keepfold {version} is ready', { version: u.version }) : t('Restart to update: Keepfold {version} is ready. Status shows the command.', { version: u.version });
  return (
    <Tip label={title} side="bottom">
      {installer
        ? <Btn sm onClick={() => void applyUpdate()}><Icon icon={Download} size={16} />{t('Restart to update')}</Btn>
        : <Btn sm href="/manage#settings/status"><Icon icon={Download} size={16} />{t('Restart to update')}</Btn>}
    </Tip>
  );
}

/** The notice row above a page: what the data is (loading, old, a snapshot) and the one action that fixes it. It draws nothing
 *  when everything is fine. `inline` is the copy in the Brain List's filter row, where the page's own row is a flow item instead of a float
 *  over the table (it has no id: the page's own copy keeps #notices). */
export default function Notices({ inline }: { inline?: boolean }) {
  const { home, stale, update } = useStore(dash);
  const hm = (home?.as_of ?? '').slice(11, 16);
  let text = '';
  if (!home) text = stale === 'key' ? t('Open Keepfold from the tray or Start menu.') : (warmed() ? t('Loading your notes') : t('Loading your notes (up to a minute after Keepfold starts)'));
  else if (LIVE && stale) text = stale === 'key' ? t('Open Keepfold from the tray or Start menu.') : t('Keepfold is not answering. Your view is from {time}.', { time: hm });
  else if (!LIVE && home.as_of && Date.now() - Date.parse(home.as_of) > 12 * 36e5) text = t('A snapshot from {day}. Open Keepfold for the live view.', { day: fmtDay(home.day || home.as_of.slice(0, 10)) });
  const retry = LIVE && stale === 'down';
  const upd = LIVE && !!update;
  if (!text && !upd && !(home && !LIVE)) return null;
  const day = home ? fmtDay(home.day || (home.as_of ?? '').slice(0, 10)) : '';
  return (
    <div className="ks-notice" {...(inline ? { 'data-inline': '' } : { id: 'notices' })}>
      {text && <p className="k-pill ks-state" role="status" title={text}><Icon icon={CircleAlert} size={15} /><span>{text}</span></p>}
      {retry && <Btn sm onClick={() => void pollNow()}>{t('Try again')}</Btn>}
      {home && !LIVE && hm && <Pill className="ks-asof" title={t('Built {day} {year}, {time}', { day, year: (home.as_of ?? '').slice(0, 4), time: hm })}>{t('As of')} {hm}</Pill>}
      <UpdateChip />
    </div>
  );
}
