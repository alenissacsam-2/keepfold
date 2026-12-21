import { useEffect } from 'react';
import { createStore } from '../store';

// Esc closes one thing at a time. Base UI dialogs (the palette) close themselves; every other
// layer (the reader or inspector, Look, the 90-second check) registers here while it is open, and
// the most recently opened closes first. When nothing was open, Esc is left alone so a later
// listener can clear the Focus Lens (`!e.defaultPrevented`).
const open: (() => void)[] = [];

/** A layer is open until the returned function is called; Esc calls `close`. */
export function pushLayer(close: () => void): () => void {
  open.push(close);
  return () => {
    const i = open.lastIndexOf(close);
    if (i >= 0) open.splice(i, 1);
  };
}

/** Esc: close the newest layer. True when there was one. */
export function escapeLayer(): boolean {
  const top = open.pop();
  top?.();
  return !!top;
}

export function useLayer(active: boolean, close: () => void) {
  useEffect(() => (active ? pushLayer(close) : undefined), [active, close]);
}

// The palette is a Base UI dialog: it owns its own Esc, so the stack steps aside while it is open.
export const palette = createStore({ open: false, q: '', from: null as HTMLElement | null });
export function openPalette() {
  const p = palette.get();
  if (p.open) return;
  const a = document.activeElement;
  palette.set({ open: true, from: a instanceof HTMLElement && a !== document.body ? a : null });
}
export const closePalette = () => palette.set({ open: false });

// A view that answers to the digit keys itself (the Study review's 1 to 4) holds the section keys while it is open.
export const keyHold = createStore({ held: false });
