/* Chips: choice chips, fully round, 32 px tall, an edge border; chosen means an ink fill with eye text. One look, two roles that
   never share a group:
     kind="one"   a one-of-many choice (edition, runner): a Base UI RadioGroup drawn as chips. Arrow keys move and choose.
     kind="many"  pick-any (the six picks, size chips): a group of toggle buttons with aria-pressed. The caller decides what a
                  press does (pick-any adds or removes; Context packs' size chips press one and release the rest).

   Props:
     label     the group's accessible name (a visible heading elsewhere is not enough)
     options   { value, label, disabled? }[]; `label` may be a node but its text is the chip's name
     kind      "one" or "many"
     value     one: the chosen value; many: the pressed values
     onChange  one: (value) when another chip is chosen
     onToggle  many: (value, nextPressed) when a chip is pressed or released
     id        DOM id of the group */
import { Radio } from '@base-ui/react/radio';
import { RadioGroup } from '@base-ui/react/radio-group';
import type { ReactNode } from 'react';

type Option = { value: string; label: ReactNode; disabled?: boolean; id?: string };
type Props = { label: string; options: Option[]; id?: string } & (
  | { kind: 'one'; value: string; onChange: (value: string) => void }
  | { kind: 'many'; value: string[]; onToggle: (value: string, pressed: boolean) => void }
);

export default function Chips(p: Props) {
  if (p.kind === 'one') {
    return (
      <RadioGroup id={p.id} className="chips" aria-label={p.label} value={p.value} onValueChange={(v) => p.onChange(v as string)}>
        {p.options.map((o) => (
          <Radio.Root key={o.value} value={o.value} disabled={o.disabled} className="chip">{o.label}</Radio.Root>
        ))}
      </RadioGroup>
    );
  }
  return (
    <div id={p.id} className="chips" role="group" aria-label={p.label}>
      {p.options.map((o) => {
        const on = p.value.includes(o.value);
        return (
          <button key={o.value} id={o.id} type="button" className="chip" aria-pressed={on} disabled={o.disabled} onClick={() => p.onToggle(o.value, !on)}>{o.label}</button>
        );
      })}
    </div>
  );
}
