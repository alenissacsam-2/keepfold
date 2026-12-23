import { useCallback, useLayoutEffect, useSyncExternalStore } from 'react';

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

const held = new Map<string, number>();
/** A data flag on <html> while a thing is on screen: the CSS selects html[data-name] in place of :root:has(...), which the browser re-checks on every DOM change.
 *  The code that owns the state sets it (a dock, the full Brain, an open dialog). A layout effect, so the flag is there in the first frame; counted, so two owners may share a flag. */
export function useHtmlFlag(name: string, on = true) {
  useLayoutEffect(() => {
    if (!on) return;
    held.set(name, (held.get(name) ?? 0) + 1);
    document.documentElement.setAttribute('data-' + name, '');
    return () => {
      const n = (held.get(name) ?? 1) - 1;
      held.set(name, n);
      if (!n) document.documentElement.removeAttribute('data-' + name);
    };
  }, [name, on]);
}
