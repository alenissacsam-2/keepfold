import { useEffect } from 'react';
import { announce } from './feedback';
import { t } from './i18n';
import { app } from './state';
import { useStore } from './store';

/** A request failed and is being tried again (api.ts): a small pill in the page head, never a block. It fades in after 300 ms,
 *  so a retry that lands at once leaves no flash; the page stays usable. A screen reader hears it through the page's live region. */
export default function Reconnecting() {
  const on = useStore(app).reconnecting;
  useEffect(() => {
    if (on) announce(t('Reconnecting…'));
  }, [on]);
  if (!on) return null;
  return (
    <span className="k-pill ks-reconnect">
      <i className="ks-reconnect-ring" aria-hidden="true" />
      {t('Reconnecting…')}
    </span>
  );
}
