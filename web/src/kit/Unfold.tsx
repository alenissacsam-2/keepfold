import type { ReactNode } from 'react';

/** A panel that opens in place: its grid row goes 0fr to 1fr while it fades in (base.css .unfold), so what is below glides down and no text squashes.
 *  The child keeps its own box (margin, padding, fill). Mount it when the panel should show; a key or reduced motion snaps the height and keeps the fade. */
export default function Unfold({ children }: { children: ReactNode }) {
  return (
    <div className="unfold">
      <div className="unfold-in">{children}</div>
    </div>
  );
}
