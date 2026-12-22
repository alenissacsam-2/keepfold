import { Switch as BaseSwitch } from '@base-ui/react/switch';
import { useState } from 'react';
import { canMove } from '../motion';

type Props = { checked: boolean; onChange: (next: boolean) => void; disabled?: boolean; id?: string; 'aria-labelledby'?: string; 'aria-describedby'?: string; 'aria-label'?: string };

/** A switch for a setting that applies at once (a role=switch button). The thumb springs across and squashes once in the middle; a key press, or reduced motion, moves it with no squash. */
export default function Switch({ checked, onChange, ...rest }: Props) {
  const [squash, setSquash] = useState(false);
  return (
    <BaseSwitch.Root className="k-sw" checked={checked} data-squash={squash || undefined} data-sound="tap" {...rest}
      onCheckedChange={(next) => { setSquash(canMove()); onChange(next); }}>
      <BaseSwitch.Thumb className="k-sw-thumb" onAnimationEnd={() => setSquash(false)} />
    </BaseSwitch.Root>
  );
}
