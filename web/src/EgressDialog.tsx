import { t, tr } from './i18n';
import { useEffect } from 'react';
import { State } from './Board';
import DateLabel from './DateLabel';
import DialogSheet from './DialogSheet';
import SettingsRow from './SettingsRow';
import { Dialog } from '@base-ui/react/dialog';
import { egress } from './actions';
import { app, type EgressRow } from './state';
import { createStore, useStore } from './store';

/* R16 "What can leave this PC": opened from the header badge (#local-badge). Each destination of egress.REGISTRY is a
   settings row: its state (On, Off, Only when you click; a loopback entry has none), the destination, and
   "What. When. Last run: <time or never>." GET /api/egress runs on each badge click before the dialog opens (the badge is
   aria-busy until it answers); boot and the switches' POSTs refresh it elsewhere (App, actions.tsx). Close takes the first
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

function Dest({ r }: { r: EgressRow }) {
  const auto = !r.loopback && r.switch !== 'click'; // a config switch: on or off, with a plain date
  const state = r.loopback ? null : auto ? (r.on ? <State s="ok" word={t('On')} /> : <State s="off" />) : <State s="warn" word={t('Only when you click')} />;
  return (
    <SettingsRow
      id={r.module ? `egress-${r.module.replace(/\W+/g, '-')}` : undefined}
      state={state ?? <span />}
      label={<span data-user-content>{r.dest}</span>}
      detail={<><span data-user-content>{`${upper1(r.what)}. ${upper1(r.when)}.`}</span>{auto && <>{' '}{r.last_run ? tr('Last run: {ts}.', { ts: <DateLabel ts={r.last_run} /> }) : t('Last run: never.')}</>}</>}
    />
  );
}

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
      title={t('What can leave this PC')}
      titleId="egress-title"
      bodyId="egress-body"
      initialFocus={() => document.getElementById('egress-close')}
      footer={<Dialog.Close id="egress-close" className="btn btn-secondary">{t('Close')}</Dialog.Close>}
    >
      {rows.map((r, i) => <Dest key={r.module ?? i} r={r} />)}
    </DialogSheet>
  );
}
