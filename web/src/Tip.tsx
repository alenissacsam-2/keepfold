import { Tooltip } from '@base-ui/react/tooltip';
import type { ReactElement } from 'react';

// A tooltip for an icon-only control. The control keeps its full accessible name; the tip is for
// sighted users only.
export default function Tip({ label, children }: { label: string; children: ReactElement }) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger render={children} />
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-pos" side="right" sideOffset={8}>
          <Tooltip.Popup className="tip">{label}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
