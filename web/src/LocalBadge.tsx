import { Lock } from 'lucide-react';
import { Icon } from './kit';
import { t } from './i18n';
import { egressUi, openEgress } from './EgressDialog';
import { app } from './state';
import { useStore } from './store';

// what the badge names for each automatic call that is on (egress.REGISTRY's module)
// 'A and B and C' as one key per shape, so a translation can reorder it (English is unchanged)
const andList = (xs: (string | undefined)[]): string => xs.length <= 1 ? (xs[0] ?? '') : t('{a} and {b}', { a: xs[0] ?? '', b: andList(xs.slice(1)) });
const EGRESS_ON: Record<string, string> = { 'update.py': 'update check', 'cloudllm.py': 'cloud model' };

/** The privacy pill at the top of every page. It says "Kept on this computer" until an automatic call is on, then names it; a
 *  click opens "What can leave this PC" (EgressDialog). The state is in the words and the lock, never in colour alone. */
export default function LocalBadge() {
  const e = useStore(app).egress;
  const busy = useStore(egressUi).busy;
  if (!e || !Array.isArray(e.rows)) return null; // an app without the route
  const on = e.rows.filter((r) => r.on === true && !r.loopback);
  return (
    <button type="button" id="local-badge" className="k-pill k-pill-btn" data-on={on.length > 0} aria-busy={busy || undefined} aria-haspopup="dialog" onClick={openEgress}>
      <Icon icon={Lock} size={15} />
      <span id="lb-net">{on.length ? t('Local, plus {apps}', { apps: andList(on.map((r) => EGRESS_ON[r.module ?? ''] || r.dest)) }) : t('Kept on this computer')}</span>
      <span id="lb-apps" className="visually-hidden">{t('Connected AI apps: {n}', { n: Number(e.apps) || 0 })}</span>
    </button>
  );
}
