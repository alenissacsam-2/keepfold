import { useEffect, useState } from 'react';

const KEY = 'keepfold.key';

// The key arrives once as ?t= (the opened link), stays in this tab's sessionStorage, and the
// address bar is cleaned; every call sends it as X-Keepfold-Token (as /manage's app.js does).
function readKey(): string {
  let key = new URLSearchParams(location.search).get('t') ?? '';
  try {
    if (key) sessionStorage.setItem(KEY, key);
    else key = sessionStorage.getItem(KEY) ?? '';
  } catch {
    /* storage blocked: reopen the printed link after a reload */
  }
  history.replaceState(null, '', location.pathname + location.hash);
  return key;
}
const T = readKey();

type Status = { land?: string };

// The snapshot has no server: its data is a JSON block in the page, and nothing is fetched.
function embedded(): Status | null {
  const el = document.getElementById('data');
  return el ? (JSON.parse(el.textContent ?? '{}') as Status) : null;
}

export default function App() {
  const [land, setLand] = useState<string | null>(null);
  const [gone, setGone] = useState('');
  useEffect(() => {
    const snap = embedded();
    if (snap) {
      setLand(snap.land ?? '');
      return;
    }
    const reopen = document.getElementById('root')?.dataset.reopen || 'Run keepfold app again to reopen it.';
    fetch('/api/status', { headers: { 'X-Keepfold-Token': T } })
      .then((r) => {
        if (r.status === 401) {
          setGone('This page lost its key. ' + reopen);
          return null;
        }
        return r.ok ? (r.json() as Promise<Status>) : null;
      })
      .then((s) => s && setLand(s.land ?? ''))
      .catch(() => setGone('The app is not answering.'));
  }, []);
  return (
    <main className="skeleton mx-auto my-6 max-w-3xl rounded-sheet border border-crease bg-sheet p-4 text-ink shadow-rest">
      <h1 className="mb-2 text-3xl font-bold font-stretch-expanded">Keepfold</h1>
      {gone ? (
        <p className="gone border border-edge p-2" role="alert" id="gone">
          {gone}
        </p>
      ) : (
        <p id="land" className="text-ink-soft">Next screen: {land ?? '...'}</p>
      )}
    </main>
  );
}
