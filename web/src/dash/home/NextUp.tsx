import { Board } from '../../Board';
import Button from '../../Button';
import { t, tn } from '../../i18n';
import { TITLES } from '../sections';
import { show } from '../route';
import { Foot, FocusAct, CopyAct, PageLink, RegionChip, ShowAct, StateWord, hoverProps } from './ui';
import { useCtx } from './ctx';
import type { Item } from './model';

const CAP = 8;
// a subject's stays-sharp line, worded from home.py's `unit` and `v`
const keepLine = (k: { unit: string; v: number }) => (k.unit === 'under_day' ? t('Stays sharp under a day') : k.unit === 'days' ? tn(k.v, 'Stays sharp about {n} day', 'Stays sharp about {n} days')
  : k.unit === 'weeks' ? t('Stays sharp about {n} weeks', { n: k.v }) : k.unit === 'months' ? t('Stays sharp about {n} months', { n: k.v }) : t('Not enough checks yet'));

/** Next up: a real table (the caption is its name; the board's h2 is what the eye reads). */
export default function NextUp({ items, coldOpen, onCold }: { items: Item[]; coldOpen: boolean; onCold: () => void }) {
  const c = useCtx(), h = c.home;
  const more = items.length - CAP;
  const keeps = ((h.next_up || []) as { subject?: { title: string }; keep?: { unit: string; v: number } }[]).filter((g) => g.subject && g.keep);
  const cold = c.live && h.cold_check ? (
    <Button id="cold-open" aria-label={t('Start a 90-second check of what is due')} aria-expanded={coldOpen} onClick={onCold}>{t('90-second check')}</Button>
  ) : undefined;
  return (
    <Board id="next-up" title={t('Next up')} action={cold}>
      {items.length > 0 && (
        <div className="nu-wrap">
          <table className="nu">
            <caption className="visually-hidden">{t('Next up')}</caption>
            <thead>
              <tr>
                <th scope="col">{t('Time')}</th>
                <th scope="col">{t('Item')}</th>
                <th scope="col">{t('Topic')}</th>
                <th scope="col">{t('Status')}</th>
                <th scope="col"><span className="visually-hidden">{t('Actions')}</span></th>
              </tr>
            </thead>
            <tbody>
              {items.slice(0, CAP).map((it, i) => {
                const page = c.byId.has(it.id);
                return (
                  <tr key={`${i}-${it.id}`} {...(page ? hoverProps(it.id) : {})}>
                    <td className="nu-time tabular">{it.time}</td>
                    <td className="nu-item">
                      <PageLink id={it.id} className="nu-ttl">{it.title}</PageLink>
                      {it.why && <span className="brow-sub">{it.why}</span>}
                    </td>
                    <td className="nu-topic"><RegionChip lobe={it.lobe} subject={it.subject} /></td>
                    <td className="nu-status">{it.word ?? <StateWord state={it.state} />}</td>
                    <td className="nu-acts">
                      <div className="brow-acts">
                        <CopyAct text={it.prompt} />
                        {page && <ShowAct id={it.id} />}
                        {page && c.inBrain(it.id) && <FocusAct id={it.id} />}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {!items.length ? (
        <Foot>{c.studies ? t('Board clear. Nothing due. Run /keepfold in Claude to start something new.') : t('Nothing next. Open loops and decisions that come due show here.')}</Foot>
      ) : more > 0 ? (
        <Foot>
          <Button variant="quiet" onClick={() => show(c.studies ? 'study' : 'ideas')}>{t('{n} more in {where}', { n: String(more), where: c.studies ? TITLES.study : TITLES.ideas })}</Button>
        </Foot>
      ) : <Foot>{t('That is everything due today.')}</Foot>}
      {keeps.length > 0 && <Foot className="hkeep">{keeps.map((g, i) => <div key={i}>{t('{subject}: {line}', { subject: g.subject!.title, line: keepLine(g.keep!) })}</div>)}</Foot>}
    </Board>
  );
}
