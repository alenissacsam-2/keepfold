import { createContext, useContext, useMemo, useSyncExternalStore, type ReactNode } from 'react';
import { LIVE } from '../mode';
import { dash, type Home, type Page } from '../store';
import { edition, todayOf } from './model';

// What every Home part needs from the home data, built once per data change (a delta that leaves the
// pages and the brain alone reuses the maps).
export type Ctx = {
  home: Home; byId: Map<string, Page>; openable: (id: string | undefined | null) => boolean; inBrain: (id: string) => boolean;
  personal: boolean; studies: boolean; today: string; live: boolean;
};
const C = createContext<Ctx | null>(null);
export const useCtx = () => useContext(C)!;

export function CtxProvider({ home, children }: { home: Home; children: ReactNode }) {
  const byId = useMemo(() => new Map(home.pages.map((p) => [p.id, p])), [home.pages]);
  const nodes = useMemo(() => new Set<string>((home.graph?.nodes ?? []).map((n: { id: string }) => n.id)), [home.graph]);
  const brain = useMemo(() => new Set<string>(home.brain?.nodes?.ids ?? []), [home.brain]);
  const v = useMemo<Ctx>(() => ({
    home, byId, openable: (id) => !!id && (byId.has(id) || nodes.has(id)), inBrain: (id) => brain.has(id),
    ...edition(home), today: todayOf(home), live: LIVE,
  }), [home, byId, nodes, brain]);
  return <C.Provider value={v}>{children}</C.Provider>;
}

const getHome = () => dash.get().home;
/** The home data, or null while it loads: a component that reads only this is not redrawn by the
 *  poll's chip updates, only by a data change. */
export const useHome = (): Home | null => useSyncExternalStore(dash.sub, getHome);
