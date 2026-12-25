import { t } from '../../i18n';
import { fmtDay } from './model';
import { MTile, useArrive } from './arrive';
import { useCtx } from './ctx';

const HID = 'goals-h';
type Goal = { id: string; text: string; links: string[]; notes: { id: string; n: number }[]; kinds: Record<string, number>; last: string | null };
type Said = { kind: 'plan' | 'loops' | 'decisions'; id: string | null; title: string; said: number; did: number };

function kindLine(k: string, n: number): string {
  const v = { n: String(n) };
  return k === 'touched' ? t('Touched: {n}', v) : k === 'taught' ? t('Taught: {n}', v) : k === 'passed' ? t('Passed: {n}', v) : k === 'step' ? t('Steps done: {n}', v) : '';
}

function said(r: Said): string {
  const what = r.kind === 'plan' ? t('Study days: {title}', { title: r.title }) : r.kind === 'loops' ? t('Loops due') : t('Decisions to review');
  return `${what}. ${t('Planned {said}, did {did}', { said: String(r.said), did: String(r.did) })}`;
}

// Your goals: each live "Now" goal with what moved it in the last two weeks (the notes it links: touched, taught, passed, steps ticked), then what was said
// and what was done (plans, loops, decisions). Counts only, never a percentage or a verdict; a goal with nothing linked says so. Folded at read time (goal_board.py, said_did.py).
export default function Goals() {
  const { home, byId } = useCtx();
  const arrive = useArrive();
  const goals = (home.goal_board ?? []) as Goal[], rows = (home.said_did ?? []) as Said[];
  if (!goals.length && !rows.length) return null; // no empty box
  return (
    <MTile as="section" className="hm-goals" aria-labelledby={HID} {...arrive}>
      {goals.length > 0 && (
        <>
          <h2 id={HID} className="t-label">{t('Your goals, last 2 weeks')}</h2>
          <ul className="hm-subj">
            {goals.map((g) => {
              const kinds = Object.entries(g.kinds).map(([k, n]) => kindLine(k, n)).filter(Boolean).join(' · ');
              const line = !g.links.length ? t('No linked note yet.') : kinds ? kinds : t('Nothing moved it in the last 2 weeks.');
              return (
                <li key={g.id}>
                  <div>
                    <p className="hm-open" data-user-content>{g.text}</p>
                    <p className="hm-when">{line}{g.last ? ` · ${t('Last activity: {day}', { day: fmtDay(g.last) })}` : ''}</p>
                    {g.notes.length > 0 && <p className="hm-when" data-user-content>{g.notes.map((x) => byId.get(x.id)?.title ?? x.id).join(', ')}</p>}
                  </div>
                </li>
              );
            })}
          </ul>
        </>
      )}
      {rows.length > 0 && (
        <>
          <h2 id={goals.length ? undefined : HID} className="t-label hm-goals-said">{t('Said and did')}</h2>
          <ul className="hm-subj">{rows.map((r) => <li key={`${r.kind}-${r.id}`}><p className="hm-when" data-user-content={r.kind === 'plan' || undefined}>{said(r)}</p></li>)}</ul>
        </>
      )}
    </MTile>
  );
}
