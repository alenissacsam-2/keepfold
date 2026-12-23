import { createStore, useStore } from '../../store';

// The people the learner hid from Home's People tile: a list of page ids in this browser's storage (a choice about this page, not about the note, so the
// note stays as it is). A blocked storage keeps the choice until the page closes.
const KEY = 'keepfold.home.hidden-people';
const load = (): string[] => {
  try { const v = JSON.parse(localStorage.getItem(KEY) || '[]'); return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : []; } catch { return []; }
};
const hidden = createStore({ ids: load() });
const save = (ids: string[]) => {
  hidden.set({ ids });
  try { if (ids.length) localStorage.setItem(KEY, JSON.stringify(ids)); else localStorage.removeItem(KEY); } catch { /* storage blocked: kept until the page closes */ }
};

export const useHiddenPeople = () => useStore(hidden).ids;
export const hidePerson = (id: string) => { if (!hidden.get().ids.includes(id)) save([...hidden.get().ids, id]); };
export const showPerson = (id: string) => save(hidden.get().ids.filter((x) => x !== id));
export const showAllPeople = () => save([]);
