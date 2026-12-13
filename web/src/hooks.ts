import { useSyncExternalStore } from 'react';

// Read the query on every render and re-render in the same task as the "change" event, so no frame is drawn with the old answer.
export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    (notify) => {
      const m = matchMedia(query);
      m.addEventListener('change', notify);
      return () => m.removeEventListener('change', notify);
    },
    () => matchMedia(query).matches,
  );
}
export const REDUCE = '(prefers-reduced-motion: reduce)';
export const reduced = () => matchMedia(REDUCE).matches;
export const useReduced = () => useMedia(REDUCE);
