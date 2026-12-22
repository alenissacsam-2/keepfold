import { useRef, type PointerEvent } from 'react';
import { DUR, CSS_EASE } from '../motion';
import { reduced } from '../hooks';

// Drag a bottom sheet down to dismiss (KEEPFOLD-PREMIUM-UI 4.4): spread `grip` on the handle and the title. The pointer is captured, so the finger can leave the
// handle; upward pull is damped (it stretches a few px and stops); a quick flick or a pull past a third of the sheet closes it, anything less springs back.
const FLICK = 0.5; // px per ms
const FAR = 1 / 3; // of the sheet's height
const damp = (dy: number) => (dy < 0 ? -Math.min(24, 2 * Math.sqrt(-dy)) : dy);

export function useSheetDrag(onClose: () => void) {
  const sheet = useRef<HTMLElement | null>(null);
  const drag = useRef<{ y0: number; v: number; y: number; t: number; id: number } | null>(null);
  const move = (dy: number, ms = 0) => {
    const el = sheet.current;
    if (!el) return;
    el.style.transition = ms ? `transform ${ms}ms ${CSS_EASE.out}` : 'none';
    el.style.transform = dy ? `translateY(${dy}px)` : '';
  };
  const grip = {
    onPointerDown(e: PointerEvent<HTMLElement>) {
      if (e.button) return;
      sheet.current = e.currentTarget.closest<HTMLElement>('.ks-sheet');
      e.currentTarget.setPointerCapture(e.pointerId);
      drag.current = { y0: e.clientY, v: 0, y: e.clientY, t: e.timeStamp, id: e.pointerId };
    },
    onPointerMove(e: PointerEvent<HTMLElement>) {
      const d = drag.current;
      if (!d || d.id !== e.pointerId) return;
      const dt = e.timeStamp - d.t;
      if (dt > 0) d.v = 0.8 * d.v + 0.2 * ((e.clientY - d.y) / dt); // smoothed speed, down is positive
      d.y = e.clientY;
      d.t = e.timeStamp;
      move(damp(e.clientY - d.y0));
    },
    onPointerUp(e: PointerEvent<HTMLElement>) {
      const d = drag.current;
      drag.current = null;
      const el = sheet.current;
      if (!d || !el) return;
      const dy = e.clientY - d.y0;
      if (d.v > FLICK || dy > el.offsetHeight * FAR) {
        const ms = reduced() ? 0 : DUR.sheetOut;
        move(el.offsetHeight, ms);
        window.setTimeout(onClose, ms);
      } else move(0, reduced() ? 0 : DUR.sheetIn);
    },
    onPointerCancel() {
      drag.current = null;
      move(0, reduced() ? 0 : DUR.sheetIn);
    },
  };
  return grip;
}
