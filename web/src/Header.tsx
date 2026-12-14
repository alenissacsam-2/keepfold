import { t } from './i18n';
import Logo from './Logo';
import { egressUi, openEgress } from './EgressDialog';
import { app } from './state';
import { useStore } from './store';

// what the badge names for each automatic call that is on (egress.REGISTRY's module)
// 'A and B and C' as one key per shape, so a translation can reorder it (English is unchanged)
const andList = (xs: (string | undefined)[]): string => xs.length <= 1 ? (xs[0] ?? '') : t('{a} and {b}', { a: xs[0] ?? '', b: andList(xs.slice(1)) });
const EGRESS_ON: Record<string, string> = { 'update.py': 'update check', 'cloudllm.py': 'cloud model' };

// The Local badge (R16): a 32 px chip with a state and a glyph, never colour alone. Amber (the ochre) is the border and
// the glyph only; the words stay ink. Its click opens "What can leave this PC" (EgressDialog).
function LocalBadge() {
  const e = useStore(app).egress;
  const busy = useStore(egressUi).busy;
  if (!e || !Array.isArray(e.rows)) return null; // an app without the route
  const on = e.rows.filter((r) => r.on === true && !r.loopback);
  return (
    <button type="button" id="local-badge" className="local-badge" data-on={on.length > 0} aria-busy={busy || undefined} aria-haspopup="dialog" onClick={openEgress}>
      <svg className="lb-glyph" width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" focusable="false">
        <circle cx="5" cy="5" r="4" fill="none" stroke="currentColor" strokeWidth="1.5" />
        {on.length === 0 ? <circle cx="5" cy="5" r="2.5" fill="currentColor" /> : <path d="M5 1a4 4 0 0 1 0 8Z" fill="currentColor" />}
      </svg>
      <span id="lb-net">{on.length ? t('Local, plus {apps}', { apps: andList(on.map((r) => EGRESS_ON[r.module ?? ''] || r.dest)) }) : t('Local only')}</span>
      <span id="lb-apps" className="lb-apps">{t('Connected AI apps: {n}', { n: Number(e.apps) || 0 })}</span>
    </button>
  );
}

export default function Header() {
  return (
    <header className="top" inert={!!useStore(app).gone}>
      <Logo variant="lockup" size={36} />
      <LocalBadge />
    </header>
  );
}
