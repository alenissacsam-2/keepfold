import { Select as BaseSelect } from '@base-ui/react/select';
import { Check, ChevronDown } from 'lucide-react';
import type { ReactNode } from 'react';

export type SelectItem<V extends string | number> = { value: V; label: string; lang?: string; extra?: ReactNode };
type Props<V extends string | number> = {
  value: V; onChange: (value: V) => void; groups: { label?: string; items: SelectItem<V>[] }[];
  id?: string; name?: string; className?: string; /* name: the trigger's aria-label, when a visible <label htmlFor> does not name it */
};

/** The one picker for a list longer than a Seg holds: a pill trigger whose chevron turns, and a matte list that opens from the trigger (origin-aware enter and exit, parts.css). */
export default function Select<V extends string | number>({ value, onChange, groups, id, name, className }: Props<V>) {
  const items = groups.flatMap((g) => g.items).map(({ value, label }) => ({ value, label }));
  const trigger = `k-sel${className ? ' ' + className : ''}`;
  const row = (o: SelectItem<V>) => (
    <BaseSelect.Item key={o.value} value={o.value} className="k-pop-item" data-opt={o.value} lang={o.lang}>
      <BaseSelect.ItemIndicator className="k-pop-check"><Check size={14} strokeWidth={2} aria-hidden="true" /></BaseSelect.ItemIndicator>
      <BaseSelect.ItemText lang={o.lang}>{o.label}</BaseSelect.ItemText>
      {o.extra && <span className="k-pop-extra">{o.extra}</span>}
    </BaseSelect.Item>
  );
  return (
    <BaseSelect.Root value={value} items={items} onValueChange={(v) => v != null && onChange(v)}>
      <BaseSelect.Trigger id={id} className={trigger} aria-label={name}>
        <BaseSelect.Value />
        <BaseSelect.Icon className="k-sel-chev"><ChevronDown size={16} strokeWidth={1.8} aria-hidden="true" /></BaseSelect.Icon>
      </BaseSelect.Trigger>
      <BaseSelect.Portal>
        <BaseSelect.Positioner className="k-pop-pos" sideOffset={4} alignItemWithTrigger={false}>
          <BaseSelect.Popup className="k-pop">
            <BaseSelect.List>
              {groups.map((g, i) => (g.label ? (
                <BaseSelect.Group key={g.label}>
                  <BaseSelect.GroupLabel className="k-pop-group">{g.label}</BaseSelect.GroupLabel>
                  {g.items.map(row)}
                </BaseSelect.Group>
              ) : <div key={i}>{g.items.map(row)}</div>))}
            </BaseSelect.List>
          </BaseSelect.Popup>
        </BaseSelect.Positioner>
      </BaseSelect.Portal>
    </BaseSelect.Root>
  );
}
