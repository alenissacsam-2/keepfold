import { useEffect, useState } from 'react';
import { dcached } from '../api';
import type { Brain3 } from './model';

// The brain's mesh (about 720 KB) is not in the home: the home names it (`mesh_ref`, a hash of its bytes) and it is fetched once per
// ref from /api/home/mesh (the browser keeps it and revalidates with its ETag). A snapshot page carries `mesh` itself and never fetches.
type Mesh = unknown[];
const got = new Map<string, Mesh>();
const asked = new Map<string, Promise<Mesh>>();

function fetchMesh(ref: string): Promise<Mesh> {
  let p = asked.get(ref);
  if (!p) {
    p = dcached<Mesh>('/api/home/mesh?h=' + encodeURIComponent(ref)).then((m) => { got.set(ref, m); return m; });
    p.catch(() => asked.delete(ref)); // a failed fetch can be asked again
    asked.set(ref, p);
  }
  return p;
}

/** Fetch the blob's mesh when the browser is idle, so the first Brain open finds it here. Returns the cancel. */
export function prefetchMesh(ref: string | undefined): () => void {
  if (!ref || got.has(ref)) return () => {};
  const go = () => { fetchMesh(ref).catch(() => {}); };
  if (!window.requestIdleCallback) { const id = window.setTimeout(go, 1500); return () => window.clearTimeout(id); }
  const id = window.requestIdleCallback(go, { timeout: 4000 });
  return () => window.cancelIdleCallback(id);
}

/** The blob's mesh once it is here: null while it is on its way, false when it could not be fetched, undefined when the blob names none (it carries its own, or has none). */
export function useMesh(b: Brain3 | null): Mesh | null | false | undefined {
  const [, again] = useState(0);
  const [bad, setBad] = useState<string | null>(null);
  const ref = b && !b.mesh ? (b.mesh_ref as string | undefined) : undefined;
  useEffect(() => {
    if (!ref || got.has(ref)) return;
    let live = true;
    fetchMesh(ref).then(() => live && again((n) => n + 1), () => live && setBad(ref));
    return () => { live = false; };
  }, [ref]);
  if (!ref) return undefined;
  return bad === ref ? false : got.get(ref) ?? null;
}
