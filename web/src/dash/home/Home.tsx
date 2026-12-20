import { Tile } from '../../kit';
import { CtxProvider, useCtx, useHome } from './ctx';
import Anniversary from './Anniversary';
import Asked from './Asked';
import Back from './Back';
import Due from './Due';
import Grew from './Grew';
import JustKept from './Kept';
import Needs from './Needs';
import People from './People';
import Start from './Start';
import Week from './Week';
import { dueWeek } from './glance';

export { FirstRun } from './FirstRun'; // Study still shows it

// Nothing planned and nothing ever checked, or (memory edition) nothing imported: the first steps lead the page.
function useFirstRun() {
  const c = useCtx(), h = c.home;
  if (c.studies) return !!h.first_run && dueWeek(h, c.byId).count === 0;
  return !h.imported;
}

// The student edition: Needs you, then a bento of what is due, what was just kept, how the brain grew and what AI apps asked.
function Student() {
  const live = useCtx().live;
  return (
    <div className="hm-bento" data-edition="student" data-ai={live || undefined}>
      <Due />
      <JustKept />
      <Grew />
      {live && <Asked />}
    </div>
  );
}

// The memory edition: what was kept, how the brain grew, the people, the week, this day in an earlier year and the ideas that came back.
function Memory() {
  return (
    <div className="hm-bento" data-edition="memory">
      <JustKept list />
      <Grew />
      <People />
      <Tile className="hm-pair"><Week /><Anniversary /></Tile>
      <Back />
    </div>
  );
}

function Body() {
  const c = useCtx();
  const first = useFirstRun();
  return (
    <div className="hm" id="home">
      {c.live && <Needs />}
      {first && <Start />}
      {c.studies ? <Student /> : <Memory />}
    </div>
  );
}

/** Home: the page body. The greeting and the line under it are the page head (Lead.tsx, with App.tsx's PageHead); the dock is HomeDock.tsx. */
export default function Home() {
  const home = useHome();
  return home ? <CtxProvider home={home}><Body /></CtxProvider> : null;
}
