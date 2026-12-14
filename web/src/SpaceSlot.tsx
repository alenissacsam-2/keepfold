/* The space slot in the shell: a picker for the Business team server's spaces, each with its access badge and its note count. It shows
   only for the business edition with more than one space (a student or a normal install, or a team with one space, never sees it).
   The answer of /api/business carries `spaces: [{ id, name, access, count }]`; the choice is kept in localStorage
   (keepfold-space) until the server has a per-space call. The same choices are palette actions ("Switch space"). */
import { t } from './i18n';
import { Select } from '@base-ui/react/select';
import { Check, ChevronDown } from 'lucide-react';
import { useEffect } from 'react';
import { registerAction } from './palette';
import { app, setSpace, type Space } from './state';
import { useStore } from './store';

export const spacesShown = (s: { edition: string; spaces: Space[] }) => s.edition === 'business' && s.spaces.length > 1;

export default function SpaceSlot({ className }: { className?: string }) {
  const st = useStore(app);
  useEffect(() => {
    const offs = st.spaces.map((s) => registerAction({
      id: 'space-' + s.id, verb: 'Switch space', title: t('Switch to {name}', { name: s.name }), keywords: 'team space', run: () => setSpace(s.id),
      when: () => spacesShown(app.get()),
    }));
    return () => offs.forEach((o) => o());
  }, [st.spaces]);
  if (!spacesShown(st)) return null;
  const items = st.spaces.map((s) => ({ value: s.id, label: s.name }));
  return (
    <div className={className ?? 'space-slot'}>
      <Select.Root value={st.space || st.spaces[0].id} items={items} onValueChange={(v) => v && setSpace(v)}>
        <Select.Trigger className="select space-trigger" aria-label={t('Space')}>
          <Select.Value />
          <Select.Icon><ChevronDown size={16} strokeWidth={1.75} aria-hidden="true" /></Select.Icon>
        </Select.Trigger>
        <Select.Portal>
          <Select.Positioner className="select-pos" sideOffset={4} alignItemWithTrigger={false}>
            <Select.Popup className="select-popup">
              <Select.List>
                {st.spaces.map((s) => (
                  <Select.Item key={s.id} value={s.id} className="select-item space-item">
                    <Select.ItemIndicator className="select-check"><Check size={14} strokeWidth={2} aria-hidden="true" /></Select.ItemIndicator>
                    <Select.ItemText>{s.name}</Select.ItemText>
                    <span className="space-badge">{s.access}</span>
                    <span className="space-count num">{s.count}</span>
                  </Select.Item>
                ))}
              </Select.List>
            </Select.Popup>
          </Select.Positioner>
        </Select.Portal>
      </Select.Root>
    </div>
  );
}
