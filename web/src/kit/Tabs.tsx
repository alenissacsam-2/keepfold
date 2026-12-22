import { Tabs as BaseTabs } from '@base-ui/react/tabs';
import { useId, type ReactNode } from 'react';
import { SegPill } from './Seg';

/** Tabs: the same pill as Seg, for switching a panel (role tablist, tab, tabpanel; arrows move focus, Enter or Space opens). Panels are the children: `<TabPanel value="id">`. */
export function Tabs({ items, value, onChange, label, children }: { items: { id: string; label: string }[]; value: string; onChange: (id: string) => void; label: string; children: ReactNode }) {
  const group = useId();
  return (
    <BaseTabs.Root value={value} onValueChange={(v) => onChange(String(v))}>
      <BaseTabs.List className="k-seg" aria-label={label}>
        {items.map((it) => (
          <BaseTabs.Tab key={it.id} value={it.id} data-sound="tap">
            {it.id === value && <SegPill group={group} />}
            <span className="k-seg-t">{it.label}</span>
          </BaseTabs.Tab>
        ))}
      </BaseTabs.List>
      {children}
    </BaseTabs.Root>
  );
}
export const TabPanel = BaseTabs.Panel;
