import { useEffect } from 'react';
import { api, embedded } from './api';
import { toast } from './feedback';
import { t } from './i18n';
import { PrivateLock } from './shell/Privacy';
import { createStore, useStore } from './store';

// The Private switch is the server's (open after Windows Hello until Windows locks, Keepfold restarts or 30 minutes pass with no private item in use): this page only reads it and flips it.
const lock = createStore({ on: false, busy: false });

const read = () => api<{ private?: boolean }>('/api/home/version', undefined, false, true).then((v) => lock.set({ on: v.private === true }), () => undefined);

/** The Private lock beside the privacy pill on a `/manage` page, the same button the dashboard has. */
export default function AppPrivateLock({ compact }: { compact?: boolean }) {
  const { on, busy } = useStore(lock);
  useEffect(() => {
    if (embedded()) return;
    void read();
    const again = () => !document.hidden && void read(); // it relocks by itself: look again when the page is back
    document.addEventListener('visibilitychange', again);
    return () => document.removeEventListener('visibilitychange', again);
  }, []);
  if (embedded()) return null; // the snapshot has no server to ask
  const flip = async () => {
    if (busy) return;
    lock.set({ busy: true });
    try {
      const r = await api<{ unlocked?: boolean; message?: string }>(on ? '/api/home/lock' : '/api/home/unlock', {});
      if (!on && !r.unlocked) toast.error(r.message || t('Private items stay hidden.'));
      else lock.set({ on: !on });
    } catch {
      /* api() shows the app-has-stopped banner itself */
    } finally {
      lock.set({ busy: false });
    }
  };
  return <PrivateLock on={on} busy={busy} onToggle={() => void flip()} compact={compact} />;
}
