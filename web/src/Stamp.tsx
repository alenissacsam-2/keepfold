/* Stamp: a time said in words ("3 days ago") inside a sentence, with the exact local time as its title (the pointer's) and
   in a Tooltip after 500 ms of keyboard focus (hover-only text fails keyboard users). It is SettingsRow's `time` for a time
   that lives in the detail line rather than the value cell.

   Props:
     ts     the ISO time; "" or a bad date draws nothing
     words  what to say (default daysAgo(ts)) */
import { Tooltip } from '@base-ui/react/tooltip';
import { useEffect, useRef, useState } from 'react';
import { daysAgo } from './time';

export default function Stamp({ ts, words }: { ts: string; words?: string }) {
  const [tip, setTip] = useState(false);
  const t = useRef(0);
  useEffect(() => () => clearTimeout(t.current), []);
  const d = new Date(ts);
  if (isNaN(d.getTime())) return null;
  const exact = d.toLocaleString();
  return (
    <Tooltip.Root open={tip} onOpenChange={() => {}}>
      <Tooltip.Trigger
        render={
          <span
            className="stamp"
            tabIndex={0}
            title={exact}
            onFocus={(e) => {
              if (e.currentTarget.matches(':focus-visible')) t.current = window.setTimeout(() => setTip(true), 500);
            }}
            onBlur={() => {
              clearTimeout(t.current);
              setTip(false);
            }}
          />
        }
      >
        {words ?? daysAgo(ts)}
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-pos" side="top" sideOffset={6}>
          <Tooltip.Popup className="tip">{exact}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}
