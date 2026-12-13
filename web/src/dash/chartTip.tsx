import { useCallback, useEffect, useState, type ReactNode } from 'react';

// The hover and focus tooltip of a chart mark: one element near the mark, built from elements (never a
// string), shown for the mark in `at`. The mark keeps its own full label; the tip is for the eye, so it
// is aria-hidden. Esc or leaving the mark hides it.
type At = { x: number; y: number; parts: ReactNode };
export function useChartTip() {
  const [at, setAt] = useState<At | null>(null);
  const hide = useCallback(() => setAt(null), []);
  const show = useCallback((el: Element, parts: ReactNode) => {
    const r = el.getBoundingClientRect();
    setAt({ x: Math.round(r.left + r.width / 2), y: Math.round(r.bottom + 6), parts });
  }, []);
  useEffect(() => {
    if (!at) return;
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape') hide(); };
    document.addEventListener('keydown', k);
    return () => document.removeEventListener('keydown', k);
  }, [at, hide]);
  const node = at && (
    <div className="ctip" aria-hidden="true" style={{ left: Math.min(at.x, window.innerWidth - 8), top: at.y }}>{at.parts}</div>
  );
  return { show, hide, node };
}
