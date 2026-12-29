import { useMemo, type MouseEvent } from 'react';
import { X } from 'lucide-react';
import { Icon } from '../../kit';
import { t, tn } from '../../i18n';
import { toast } from '../../feedback';
import { readerBus } from '../reader/bus';
import { MLi, MTile, useArrive } from './arrive';
import { useCtx } from './ctx';
import { hidePerson, showAllPeople, showPerson, useHiddenPeople } from './peopleHidden';
import type { Page } from '../store';
import { rankPeople, type Ranked } from './peopleRank';
import { initials } from './words';

const FACES = 4;

// The one line that says why a person is here: the notes of this week that name them, else this month's, else all that link to them.
function why(r: Ranked<Page>): string {
  if (r.week) return tn(r.week, 'In {n} note this week', 'In {n} notes this week');
  if (r.month) return tn(r.month, 'In {n} note this month', 'In {n} notes this month');
  if (r.linked) return tn(r.linked, 'In {n} note so far', 'In {n} notes so far');
  return r.page.summary || '';
}

// Move focus to the neighbouring row (or the heading) before a row goes, so a keyboard user is not left on nothing.
function keepFocus(e: MouseEvent<HTMLElement>) {
  const li = e.currentTarget.closest('li');
  const next = (li?.nextElementSibling ?? li?.previousElementSibling)?.querySelector<HTMLElement>('.hm-open');
  (next ?? e.currentTarget.closest('section')?.querySelector<HTMLElement>('h2'))?.focus();
}

/** The people the tile shows (up to four, best first) and how many are hidden: the tile, and Home's layout (a tile of one or two people stacks with the ideas), read the same list. */
export function usePeople() {
  const { home, today } = useCtx();
  const hiddenIds = useHiddenPeople();
  const hidden = useMemo(() => new Set(hiddenIds), [hiddenIds]);
  const ranked = useMemo(() => rankPeople(home.pages, today, hidden, home.mentions), [home.pages, today, hidden, home.mentions]);
  const away = useMemo(() => home.pages.filter((p) => p.kind === 'person' && hidden.has(p.id)).length, [home.pages, hidden]);
  const active = ranked.filter((r) => r.month || r.linked); // a person nothing names is shown only when no one else is
  return { shown: (active.length ? active : ranked).slice(0, FACES), away };
}

// People: who matters now, not who was touched last. Ranked by the notes and chats of the last week or month that name or link them (peopleRank.ts),
// up to four, each with the reason in a line; a person can be hidden from here (the note stays). A person's page stays private unless it says
// private: false, so what shows here is what the dashboard may show.
export default function People() {
  const arrive = useArrive(), row = useArrive(true);
  const { shown, away } = usePeople();
  if (!shown.length && !away) return null; // no empty box
  const hide = (e: MouseEvent<HTMLButtonElement>, id: string, name: string) => {
    keepFocus(e);
    hidePerson(id);
    toast(t('{name} is hidden from Home.', { name }), { action: [t('Undo'), () => showPerson(id)] });
  };
  return (
    <MTile as="section" className="hm-people" data-few={shown.length <= 2 || undefined} aria-labelledby="people-h" {...arrive}>
      <h2 id="people-h" className="t-label" tabIndex={-1}>{t('People')}</h2>
      {shown.length > 0 ? (
        <ul className="hm-people-list">
          {shown.map((r, i) => (
            <MLi key={r.page.id} {...row}>
              <span className="hm-face" data-hue={i} aria-hidden="true">{initials(r.page.title)}</span>
              <div>
                <button type="button" className="hm-open t-title" data-user-content onClick={(e) => readerBus.open(r.page.id, e.currentTarget)}>{r.page.title}</button>
                {why(r) && <p className="hm-when" data-user-content={r.week || r.month || r.linked ? undefined : ''}>{why(r)}</p>}
              </div>
              <button type="button" className="hm-hide" aria-label={t('Hide {name} from Home', { name: r.page.title })} onClick={(e) => hide(e, r.page.id, r.page.title)}><Icon icon={X} size={14} /></button>
            </MLi>
          ))}
        </ul>
      ) : <p className="hm-soft">{t('Everyone is hidden.')}</p>}
      {away > 0 && <button type="button" className="hm-people-show" onClick={showAllPeople}>{t('Show hidden people')}</button>}
    </MTile>
  );
}
