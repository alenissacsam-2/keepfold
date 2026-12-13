import { Board } from '../../Board';
import Button from '../../Button';
import { show } from '../route';
import { Foot, FocusAct, CopyAct, PageLink, RegionChip, ShowAct, StateWord, hoverProps } from './ui';
import { useCtx } from './ctx';
import type { Item } from './model';

const CAP = 8;

/** Next up: a real table (the caption is its name; the board's h2 is what the eye reads). */
export default function NextUp({ items, coldOpen, onCold }: { items: Item[]; coldOpen: boolean; onCold: () => void }) {
  const c = useCtx(), h = c.home;
  const more = items.length - CAP;
  const keeps = ((h.next_up || []) as { subject?: { title: string }; keep?: { text: string } }[]).filter((g) => g.subject && g.keep);
  const cold = c.live && h.cold_check ? (
    <Button id="cold-open" aria-label="Start a 90-second check of what is due" aria-expanded={coldOpen} onClick={onCold}>90-second check</Button>
  ) : undefined;
  return (
    <Board id="next-up" title="Next up" action={cold}>
      {items.length > 0 && (
        <div className="nu-wrap">
          <table className="nu">
            <caption className="visually-hidden">Next up</caption>
            <thead>
              <tr>
                <th scope="col">Time</th>
                <th scope="col">Item</th>
                <th scope="col">Topic</th>
                <th scope="col">Status</th>
                <th scope="col"><span className="visually-hidden">Actions</span></th>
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
        <Foot>{c.studies ? 'Board clear. Nothing due. Run /keepfold in Claude to start something new.' : 'Nothing next. Open loops and decisions that come due show here.'}</Foot>
      ) : more > 0 ? (
        <Foot>
          <Button variant="quiet" onClick={() => show(c.studies ? 'study' : 'ideas')}>{`${more} more in ${c.studies ? 'Study' : 'Ideas'}`}</Button>
        </Foot>
      ) : <Foot>That is everything due today.</Foot>}
      {keeps.length > 0 && <Foot className="hkeep">{keeps.map((g, i) => <div key={i}>{`${g.subject!.title}: ${g.keep!.text}`}</div>)}</Foot>}
    </Board>
  );
}
