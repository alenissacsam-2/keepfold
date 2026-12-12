import { useEffect, useState } from 'react';

export function useMedia(query: string): boolean {
  const [on, setOn] = useState(() => matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query);
    const f = () => setOn(m.matches);
    f();
    m.addEventListener('change', f);
    return () => m.removeEventListener('change', f);
  }, [query]);
  return on;
}
export const REDUCE = '(prefers-reduced-motion: reduce)';
export const reduced = () => matchMedia(REDUCE).matches;
export const useReduced = () => useMedia(REDUCE);
