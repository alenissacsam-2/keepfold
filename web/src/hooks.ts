import { useCallback, useSyncExternalStore } from 'react';

// Read the query on every render and re-render in the same task as the "change" event, so no frame is drawn with the old answer.
export function useMedia(query: string): boolean {
  const subscribe = useCallback((notify: () => void) => {  // stable per query: a new function each render would resubscribe
    const m = matchMedia(query);
    m.addEventListener('change', notify);
    return () => m.removeEventListener('change', notify);
  }, [query]);
  return useSyncExternalStore(subscribe, () => matchMedia(query).matches);
}
export const REDUCE = '(prefers-reduced-motion: reduce)';
export const reduced = () => matchMedia(REDUCE).matches;
export const useReduced = () => useMedia(REDUCE);
