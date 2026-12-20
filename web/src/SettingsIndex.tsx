import { ChevronRight, Power } from 'lucide-react';
import { Icon, Tile } from './kit';
import { t } from './i18n';
import { quit } from './actions';
import { confirmDialog } from './feedback';
import { show } from './route';
import { META, SUBS, type SectionId } from './sections';
import { app } from './state';
import { useStore } from './store';
import { useTheme, type ThemeMode } from './theme';

// The Vault & Settings index: every sub-page as a row. The old rail's Quit and three-way theme choice live here now.
const MODES: ThemeMode[] = ['system', 'light', 'dark'];
const modeName = (m: ThemeMode) => (m === 'light' ? t('Light') : m === 'dark' ? t('Dark') : t('System'));

function ThemeChoice() {
  const { mode, set } = useTheme();
  return (
    <div className="theme-choice" role="radiogroup" aria-label={t('Theme')} data-i={MODES.indexOf(mode)}>
      {MODES.map((m) => (
        <button key={m} type="button" role="radio" aria-checked={mode === m} className="theme-opt" data-sound="tap" onClick={() => set(m)}>{modeName(m)}</button>
      ))}
    </div>
  );
}

const askQuit = () => confirmDialog({
  title: t('Stop Keepfold?'), ok: t('Quit'), run: quit,
  body: <p>{t('Running jobs are cancelled; your notes folder is not affected.')}</p>,
});

export default function SettingsIndex() {
  const edition = useStore(app).edition;
  const rows = SUBS.filter((id) => id !== 'business' || edition === 'business');
  const go = (id: SectionId) => (e: React.MouseEvent) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
    e.preventDefault();
    show(id, true);
  };
  return (
    <section id="s-settings">
      <Tile as="section" aria-label={t('Settings pages')} className="set-list">
        <ul>
          {rows.map((id) => (
            <li key={id}>
              <a href={`#settings/${id}`} className="set-row" onClick={go(id)}>
                <Icon icon={META[id].icon} />
                <span className="set-name">{META[id].title}</span>
                <Icon icon={ChevronRight} size={16} />
              </a>
            </li>
          ))}
        </ul>
      </Tile>
      <Tile as="section" aria-label={t('This computer')} className="set-list">
        <div className="set-row set-line"><span className="set-name">{t('Theme')}</span><ThemeChoice /></div>
        <button type="button" className="set-row set-quit" onClick={askQuit}><Icon icon={Power} /><span className="set-name">{t('Quit')}</span></button>
      </Tile>
    </section>
  );
}
