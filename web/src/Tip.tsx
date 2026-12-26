import { Tooltip } from '@base-ui/react/tooltip';
import type { ReactElement, ReactNode } from 'react';

// A tooltip for a control. The control keeps its full accessible name; the tip is for sighted users only
// (it replaces a native `title`, which shows late, unstyled and never on a keyboard). `side` is where it opens (the rail's
// items open to the right; header buttons open below). Esc closes it and still reaches the dialog, sheet or reader behind it (a tip never traps Esc). Delay and the instant hand-over between neighbours come from the page's Tooltip.Provider.
/** Tooltip warm-up: the first tip opens after 500 ms; once one has shown, its neighbours open at once and with no fade for 800 ms after it closes (parts.css .tip[data-instant]). */
export const TIP_TIMING = { delay: 500, timeout: 800 } as const;

export default function Tip({ label, children, side = 'right', delay }: { label: ReactNode; children: ReactElement; side?: 'top' | 'right' | 'bottom' | 'left'; /** ms before it opens, where the page's own (TIP_TIMING) is too slow for a toolbar */ delay?: number }) {
  return (
    <Tooltip.Root onOpenChange={(_, d) => d.allowPropagation()}>
      <Tooltip.Trigger render={children} {...(delay === undefined ? {} : { delay })} />
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-pos" side={side} sideOffset={8}>
          <Tooltip.Popup className="tip">{label}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
