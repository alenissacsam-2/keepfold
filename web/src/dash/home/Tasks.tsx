import { toast } from '../../feedback';
import { t } from '../../i18n';
import { createStore, useStore } from '../../store';
import { dapi } from '../api';
import { pollNow } from '../store';
import { MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { fmtDay } from './model';

const HID = 'tasks-h', SHOWN = 8;
const closed = createStore({ ids: [] as string[] }); // ticked here: kept out of the list until Home's own refresh drops them (a re-draw never brings one back)
type Loop = { id: string; title: string; due?: string | null };

// Tasks: the open loops as a checklist (the same `loops` the rest of Home reads; no new store). Ticking a box closes the loop through the app's own call
// (POST /api/home/settle {id, task: 'done'}, one undoable session); a failed tick puts the box back. Live only: the snapshot has no app to ask.
export default function Tasks() {
  const { home, live } = useCtx();
  const arrive = useArrive();
  const gone = useStore(closed).ids;
  const all = ((home.loops ?? []) as Loop[]).filter((l) => !gone.includes(l.id));
  if (!live || !all.length) return null; // no empty box
  const tick = async (id: string) => {
    try {
      await dapi('/api/home/settle', { id, task: 'done' });
    } catch (e) {
      toast.error((e as Error).message || t('The app is not answering.'));
      return;
    }
    closed.set({ ids: [...closed.get().ids, id] });
    pollNow();
  };
  return (
    <MTile as="section" className="hm-tasks" aria-labelledby={HID} {...arrive}>
      <h2 id={HID} className="t-label">{t('Tasks')}</h2>
      <ul className="hm-subj hm-tasks-list">
        {all.slice(0, SHOWN).map((l) => (
          <li key={l.id}>
            <label className="hm-task">
              <button type="button" role="checkbox" aria-checked="false" className="k-box" onClick={() => void tick(l.id)} />
              <span>
                <span className="hm-dr-t" data-user-content>{l.title}</span>
                {l.due && <span className="hm-dr-s">{t('Due {day}', { day: fmtDay(String(l.due).slice(0, 10)) })}</span>}
              </span>
            </label>
          </li>
        ))}
      </ul>
      {all.length > SHOWN && <p className="hm-when">{t('… and {n} more', { n: all.length - SHOWN })}</p>}
    </MTile>
  );
}
