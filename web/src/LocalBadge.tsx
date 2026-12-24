import { t } from './i18n';
import { egressUi, openEgress } from './EgressDialog';
import { PrivacyPill } from './shell/Privacy';
import { app } from './state';
import { useStore } from './store';

// what the badge names for each automatic call that is on (egress.REGISTRY's module)
// 'A and B and C' as one key per shape, so a translation can reorder it (English is unchanged)
const andList = (xs: (string | undefined)[]): string => xs.length <= 1 ? (xs[0] ?? '') : t('{a} and {b}', { a: xs[0] ?? '', b: andList(xs.slice(1)) });
const EGRESS_ON: Record<string, string> = { 'update.py': t('update check'), 'cloudllm.py': t('cloud model'), 'bot/client.py': t('phone bot') };

/** The privacy pill at the top of every `/manage` page: the shared PrivacyPill ("Kept on this computer", neutral, a lock), here a button
 *  that opens "What can leave this computer" (EgressDialog). The words never change: what is on is said in the dialog, to a screen reader and in
 *  the tooltip ("Local, plus update check"), never in colour. */
export default function LocalBadge() {
  const e = useStore(app).egress;
  const busy = useStore(egressUi).busy;
  if (!e || !Array.isArray(e.rows)) return null; // an app without the route
  const on = e.rows.filter((r) => r.on === true && !r.loopback);
  const note = on.length ? t('Local, plus {apps}', { apps: andList(on.map((r) => EGRESS_ON[r.module ?? ''] || r.dest)) }) : undefined;
  return (
    <PrivacyPill id="local-badge" wordsId="lb-net" on={on.length > 0} busy={busy} note={note} onOpen={openEgress}>
      <span id="lb-apps" className="visually-hidden">{t('Connected AI apps: {n}', { n: Number(e.apps) || 0 })}</span>
    </PrivacyPill>
  );
}

/** The pill the dashboard's page heads draw in the live document (shell/search.ts PillContext): the same button, or the plain pill until the egress list is in, so Home never shows none. */
export function LivePill() {
  const e = useStore(app).egress;
  return e && Array.isArray(e.rows) ? <LocalBadge /> : <PrivacyPill />;
}
