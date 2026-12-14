/* The More sheet (phone): the full section list as drawer fronts in the rail's three groups, with the same words, the
   same order and the same names as the rail, plus the three-way theme choice and Quit. A bottom sheet (a Base UI Dialog), a floating
   layer, so it takes glass (glass.css). Choosing a section closes it; Esc and a tap outside close it.
   `moreUi.set({ open })` opens it; TabBar's More slot does. */
import { t } from './i18n';
import { Dialog } from '@base-ui/react/dialog';
import DrawerFront from './DrawerFront';
import { QuitButton, ThemeChoice } from './Rail';
import { app } from './state';
import { route, show } from './route';
import { GROUPS, HOME, META } from './sections';
import { createStore, useStore } from './store';

export const moreUi = createStore({ open: false });
const close = () => moreUi.set({ open: false });

export default function MoreSheet() {
  const { open } = useStore(moreUi);
  const cur = useStore(route).current;
  const { edition, review } = useStore(app);
  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && close()}>
      <Dialog.Portal>
        <Dialog.Backdrop className="scrim msheet-scrim" />
        <Dialog.Popup id="more-sheet" className="msheet">
          <span className="msheet-grab" aria-hidden="true" />
          <Dialog.Title render={<h2 />} className="msheet-title">{t('More')}</Dialog.Title>
          {GROUPS.map((g) => (
            <div key={g.id} role="group" aria-labelledby={`more-${g.id}`} className="msheet-group">
              <p id={`more-${g.id}`} className="msheet-head">{g.title}</p>
              <div className="msheet-list">
                {g.items.filter((id) => id !== 'business' || edition === 'business').map((id) => {
                  const meta = id === 'home' ? HOME : META[id];
                  const needs = id === 'review' && review > 0;
                  return (
                    <DrawerFront
                      key={id}
                      label={meta.title}
                      srText={needs ? t(', {n} waiting', { n: review }) : undefined}
                      count={needs ? review : undefined}
                      current={id === cur}
                      href={id === 'home' ? '/' : '#' + id}
                      onClick={id === 'home' ? undefined : (e: React.MouseEvent) => {
                        e.preventDefault();
                        close();
                        show(id, true);
                      }}
                    />
                  );
                })}
              </div>
            </div>
          ))}
          <div className="msheet-foot">
            <ThemeChoice />
            <QuitButton before={close} />
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
