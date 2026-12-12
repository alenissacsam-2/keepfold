import { useSyncExternalStore } from 'react';

// One tiny external store: every module-level state (route, job, toast flag, eyes) is one of these.
export type Store<T> = { get(): T; set(p: Partial<T>): void; sub(f: () => void): () => void };

export function createStore<T extends object>(init: T): Store<T> {
  let s = init;
  const subs = new Set<() => void>();
  return {
    get: () => s,
    set(p) {
      s = { ...s, ...p };
      subs.forEach((f) => f());
    },
    sub(f) {
      subs.add(f);
      return () => {
        subs.delete(f);
      };
    },
  };
}

export const useStore = <T,>(st: Store<T>): T => useSyncExternalStore(st.sub, st.get);
