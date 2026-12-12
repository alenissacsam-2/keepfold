import { Tooltip } from '@base-ui/react/tooltip';
import type { ReactElement } from 'react';

// A tooltip for an icon-only control. The control keeps its full accessible name; the tip is for
// sighted users only. `side` is where it opens (the rail's items open to the right; the dashboard's
// header buttons open below).
export default function Tip({ label, children, side = 'right' }: { label: string; children: ReactElement; side?: 'right' | 'bottom' }) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger render={children} />
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-pos" side={side} sideOffset={8}>
          <Tooltip.Popup className="tip">{label}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
