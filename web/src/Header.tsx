import DotMatrix from './DotMatrix';
import { app } from './state';
import { useStore } from './store';

// what the badge names for each automatic call that is on (egress.REGISTRY's module)
const EGRESS_ON: Record<string, string> = { 'update.py': 'update check', 'cloudllm.py': 'cloud model' };

// The Local badge (R16): a state and a glyph, never colour alone. Its dialog is Phase 3's.
function LocalBadge() {
  const e = useStore(app).egress;
  if (!e || !Array.isArray(e.rows)) return null; // an app without the route
  const on = e.rows.filter((r) => r.on === true && !r.loopback);
  return (
    <p className="local-badge" data-on={on.length > 0}>
      <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true" focusable="false">
        <circle cx="5" cy="5" r="4" fill="none" stroke="currentColor" strokeWidth="1.5" />
        {on.length === 0 ? <circle cx="5" cy="5" r="2.5" fill="currentColor" /> : <path d="M5 1a4 4 0 0 1 0 8Z" fill="currentColor" />}
      </svg>
      <span>{on.length ? 'Local, plus ' + on.map((r) => EGRESS_ON[r.module ?? ''] || r.dest).join(' and ') : 'Local only'}</span>
      <span className="lb-apps">Connected AI apps: {Number(e.apps) || 0}</span>
    </p>
  );
}

export default function Header() {
  return (
    <header className="top" inert={!!useStore(app).gone}>
      <DotMatrix text="KEEPFOLD" size={3} label="Keepfold" />
      <LocalBadge />
    </header>
  );
}
