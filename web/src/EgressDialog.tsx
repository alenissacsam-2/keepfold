import { t, tr } from './i18n';
import { useEffect } from 'react';
import { Collapsible } from '@base-ui/react/collapsible';
import { ChevronRight, Globe, Laptop } from 'lucide-react';
import { Icon, Row as SettingsRow } from './kit';
import DateLabel from './DateLabel';
import DialogSheet from './DialogSheet';
import { Dialog } from '@base-ui/react/dialog';
import { egress } from './actions';
import { app, type EgressRow } from './state';
import { createStore, useStore } from './store';

/* R16 "What can leave this computer": opened from the header badge (#local-badge). The destinations of egress.REGISTRY come in groups (Always,
   Only when you click, Off, Stays on this computer); each is a settings row: site icon and domain, one sentence of what is sent, the last
   run at the right, and when it runs behind a chevron. GET /api/egress runs on each badge click before the dialog opens (the badge
   is aria-busy until it answers); boot and the switches' POSTs refresh it elsewhere (App, actions.tsx). Close takes the first
   focus. gone() closes it. */
const ui = createStore({ open: false, busy: false });
export const egressUi = ui;

export async function openEgress() {
  if (ui.get().busy) return;
  ui.set({ busy: true });
  try {
    const d = await egress();
    if (d && Array.isArray(d.rows)) ui.set({ open: true });
  } finally {
    ui.set({ busy: false });
  }
}

const upper1 = (s: unknown) => String(s ?? '').charAt(0).toUpperCase() + String(s ?? '').slice(1);

/** One destination: its site icon and domain, one sentence of what is sent, the last run at the right, and when it runs behind a chevron. */
function Dest({ r }: { r: EgressRow }) {
  const auto = !r.loopback && r.switch !== 'click'; // a config switch: on or off, with a plain date
  return (
    <SettingsRow
      id={r.module ? `egress-${r.module.replace(/\W+/g, '-')}` : undefined}
      label={<span className="eg-dest"><Icon icon={r.loopback ? Laptop : Globe} size={20} /><span data-user-content>{r.dest}</span></span>}
      value={auto ? (r.last_run ? tr('Last run: {ts}', { ts: <DateLabel ts={r.last_run} /> }) : t('Never run')) : undefined}
      detail={(
        <>
          <span className="block" data-user-content>{upper1(r.what)}.</span>
          <Collapsible.Root className="eg-when">
            <Collapsible.Trigger className="st-more">
              <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
              {t('When it runs')}
            </Collapsible.Trigger>
            <Collapsible.Panel><span className="block" data-user-content>{upper1(r.when)}.</span></Collapsible.Panel>
          </Collapsible.Root>
        </>
      )}
    />
  );
}

/** The three ways a destination is used, then the ones that never leave this computer. */
const groupOf = (r: EgressRow) => (r.loopback ? 'local' : r.switch === 'click' ? 'click' : r.on ? 'always' : 'off');
const GROUPS: [string, () => string][] = [['always', () => t('Always')], ['click', () => t('Only when you click')], ['off', () => t('Off')], ['local', () => t('Stays on this computer')]];

export default function EgressDialog() {
  const { open } = useStore(ui);
  const gone = useStore(app).gone;
  const rows = useStore(app).egress?.rows ?? [];
  const close = () => ui.set({ open: false });
  useEffect(() => {
    if (gone) close(); // gone() closes the dialog
  }, [gone]);
  return (
    <DialogSheet
      open={open}
      onClose={close}
      id="egress"
      title={t('What can leave this computer')}
      titleId="egress-title"
      bodyId="egress-body"
      initialFocus={() => document.getElementById('egress-close')}
      footer={<Dialog.Close id="egress-close" className="k-btn" data-sm data-variant="secondary">{t('Close')}</Dialog.Close>}
    >
      {GROUPS.map(([g, name]) => {
        const list = rows.filter((r) => groupOf(r) === g);
        return list.length > 0 && (
          <section key={g} className="eg-group" aria-labelledby={`egress-g-${g}`}>
            <h3 id={`egress-g-${g}`} className="t-label eg-name">{name()}</h3>
            {list.map((r, i) => <Dest key={r.module ?? i} r={r} />)}
          </section>
        );
      })}
    </DialogSheet>
  );
}
