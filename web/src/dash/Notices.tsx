import { CircleAlert, Download, LockOpen } from 'lucide-react';
import { Btn, Icon, LockGlyph, Pill } from '../kit';
import Tip from '../Tip';
import { t } from '../i18n';
import { useStore } from '../store';
import { MON } from './home/model';
import { LIVE } from './mode';
import { applyUpdate, dash, pollNow, setPrivate } from './store';

const fmtDay = (s: string) => (/^\d{4}-\d\d-\d\d$/.test(s) ? `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1]}` : s);

/** The dashboard's private switch (live): private items show or hide. An icon chip beside the privacy pill. */
export function PrivateToggle() {
  const { priv } = useStore(dash);
  if (!LIVE) return null;
  const label = priv ? t('Hide private items') : t('Show private items');
  return (
    <Tip label={label} side="bottom">
      <button type="button" className="k-chip k-chip-icon" aria-label={label} aria-pressed={priv} data-sound="tap" onClick={() => void setPrivate(!priv)}>
        <Icon icon={priv ? LockOpen : LockGlyph} size={16} />
      </button>
    </Tip>
  );
}

// Installer mode: a button that restarts into the prepared update; any other mode: a link to Status, where Updates shows the command.
function UpdateChip() {
  const u = useStore(dash).update;
  if (!LIVE || !u) return null;
  const installer = u.mode === 'installer';
  const title = installer ? t('Restart to update: Keepfold {version} is ready', { version: u.version }) : t('Restart to update: Keepfold {version} is ready. Status shows the command.', { version: u.version });
  return installer
    ? <Btn sm title={title} onClick={() => void applyUpdate()}><Icon icon={Download} size={16} />{t('Restart to update')}</Btn>
    : <Btn sm title={title} href="/manage#settings/status"><Icon icon={Download} size={16} />{t('Restart to update')}</Btn>;
}

/** The notice row above a page: what the data is (loading, old, a snapshot) and the one action that fixes it. It draws nothing
 *  when everything is fine. */
export default function Notices() {
  const { home, stale, update } = useStore(dash);
  const hm = (home?.as_of ?? '').slice(11, 16);
  let text = '';
  if (!home) text = stale === 'key' ? t('Open Keepfold from the tray or Start menu.') : t('Loading your notes (up to a minute after Keepfold starts)');
  else if (LIVE && stale) text = stale === 'key' ? t('Open Keepfold from the tray or Start menu.') : t('Keepfold is not answering. Your view is from {time}.', { time: hm });
  else if (!LIVE && home.as_of && Date.now() - Date.parse(home.as_of) > 12 * 36e5) text = t('A snapshot from {day}. Open Keepfold for the live view.', { day: fmtDay(home.day || home.as_of.slice(0, 10)) });
  const retry = LIVE && stale === 'down';
  const upd = LIVE && !!update;
  if (!text && !upd && !(home && !LIVE)) return null;
  const day = home ? fmtDay(home.day || (home.as_of ?? '').slice(0, 10)) : '';
  return (
    <div className="ks-notice" id="notices">
      {text && <p className="k-pill ks-state" role="status" title={text}><Icon icon={CircleAlert} size={15} /><span>{text}</span></p>}
      {retry && <Btn sm onClick={() => void pollNow()}>{t('Try again')}</Btn>}
      {home && !LIVE && hm && <Pill className="ks-asof" title={t('Built {day} {year}, {time}', { day, year: (home.as_of ?? '').slice(0, 4), time: hm })}>{t('As of')} {hm}</Pill>}
      <UpdateChip />
    </div>
  );
}
