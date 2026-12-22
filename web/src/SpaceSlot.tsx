/* The space slot in the shell: a picker for the Business team server's spaces, each with its access badge and its note count. It shows
   only for the business edition with more than one space (a student or a normal install, or a team with one space, never sees it).
   The answer of /api/business carries `spaces: [{ id, name, access, count }]`; the choice is kept in localStorage
   (keepfold-space) until the server has a per-space call. The same choices are palette actions ("Switch space"). */
import { t } from './i18n';
import { useEffect } from 'react';
import { Select } from './kit';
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
  const extra = (s: Space) => <><span className="space-badge">{s.access}</span><span className="space-count num">{s.count}</span></>;
  return (
    <div className={className ?? 'space-slot'}>
      <Select className="space-trigger" name={t('Space')} value={st.space || st.spaces[0].id} onChange={setSpace}
        groups={[{ items: st.spaces.map((s) => ({ value: s.id, label: s.name, extra: extra(s) })) }]} />
    </div>
  );
}
