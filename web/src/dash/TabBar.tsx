import { Dialog } from '@base-ui/react/dialog';
import { Brain, Ellipsis, House, Library, UserRound, type LucideIcon } from 'lucide-react';
import { createStore, useStore } from '../store';
import { t } from '../i18n';
import { show } from './route';
import { TITLES, type Section } from './sections';

// The phone's navigation (under 900 px): an ink tab bar of five slots, the four first sections and More, whose sheet lists every
// section as a drawer front. The tab bar is the page's "Sections" landmark here; the rail is it from 900 px.
export const moreUi = createStore({ open: false });
const close = () => moreUi.set({ open: false });
const ICONS: Partial<Record<Section, LucideIcon>> = { home: House, brain: Brain, library: Library, you: UserRound };
const PRIMARY: Section[] = ['home', 'brain', 'library', 'you'];

function go(s: Section) {
  return (e: React.MouseEvent) => {
    e.preventDefault();
    show(s);
  };
}

export default function TabBar({ sections, current }: { sections: Section[]; current: Section }) {
  const open = useStore(moreUi).open;
  const inMore = !PRIMARY.includes(current);
  return (
    <>
      <nav className="dtabbar" aria-label={t('Sections')}>
        {PRIMARY.filter((s) => sections.includes(s)).map((s) => {
          const Icon = ICONS[s]!;
          return (
            <a key={s} className="dtab-i" href={'#' + s} aria-current={current === s ? 'page' : undefined} onClick={go(s)}>
              <Icon size={22} strokeWidth={1.75} aria-hidden="true" />
              {TITLES[s]}
            </a>
          );
        })}
        <button type="button" className="dtab-i" aria-haspopup="dialog" aria-expanded={open} aria-current={inMore ? 'true' : undefined} onClick={() => moreUi.set({ open: true })}>
          <Ellipsis size={22} strokeWidth={1.75} aria-hidden="true" />
          {t('More')}
        </button>
      </nav>
      <Dialog.Root open={open} onOpenChange={(o) => !o && close()}>
        <Dialog.Portal>
          <Dialog.Backdrop className="scrim dmore-scrim" />
          <Dialog.Popup id="more-sheet" className="dmore">
            <span className="dmore-grab" aria-hidden="true" />
            <Dialog.Title render={<h2 />}>{t('More')}</Dialog.Title>
            <div className="dmore-list">
              {sections.map((s) => (
                <a
                  key={s}
                  className="dc-drawer"
                  href={'#' + s}
                  aria-current={s === current ? 'page' : undefined}
                  onClick={(e) => {
                    close();
                    go(s)(e);
                  }}
                >
                  <span className="dc-holder"><span className="dc-holder-label">{TITLES[s]}</span></span>
                  <span className="dc-pull" aria-hidden="true" />
                </a>
              ))}
            </div>
          </Dialog.Popup>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
