import { useMemo, useRef } from 'react';
import { t } from '../../i18n';
import { CtxProvider, useCtx, useHome } from './ctx';
import { MTile, SettledProvider, useArrive, useLaunch, useSettled } from './arrive';
import Anniversary from './Anniversary';
import Asked from './Asked';
import Back from './Back';
import Due from './Due';
import Grew from './Grew';
import JustKept from './Kept';
import Needs from './Needs';
import People from './People';
import Pickup from './Pickup';
import Start from './Start';
import Studying from './Studying';
import Week from './Week';
import { dueWeek, keptItems, onThisDay, weekDots } from './glance';

// What leads the page. The student's, nothing planned and nothing ever checked: the first steps. The memory edition's, nothing imported: the first steps too, until three things
// are kept (the page then holds real content); after that only the command line stays, as one quiet row at the foot.
function useFirstRun(): 'steps' | 'cli' | null {
  const c = useCtx(), h = c.home;
  const kept = useMemo(() => (c.studies || h.imported ? 3 : keptItems(h, c.byId, 3).length), [c.studies, c.byId, h]);
  if (c.studies) return !!h.first_run && dueWeek(h, c.byId).count === 0 ? 'steps' : null;
  if (h.imported) return null;
  return kept < 3 ? 'steps' : 'cli';
}

// The student edition: Needs you, then a bento of what is due (the tall tile at the left, holding the one filled button) beside what was just kept, how the brain
// grew and the plans going at once; under it the people, what AI apps asked, the week and the ideas that came back. A tile with nothing to say is not drawn, and
// home.css re-places the ones left (named areas, :has() for each way a tile can be missing), so no cell is empty.
function Student() {
  const live = useCtx().live;
  return (
    <>
      <div className="hm-bento" data-edition="student">
        <Due />
        <JustKept />
        <Grew />
        <Studying />
      </div>
      <div className="hm-tail" data-ai={live || undefined}>
        <People />
        {live && <Asked />}
        <Pair />
        <Back />
      </div>
    </>
  );
}

// This week beside On this day, one tile; a half with nothing to show leaves the other the whole tile (none at all when both are empty).
function Pair() {
  const { home, personal } = useCtx();
  const arrive = useArrive();
  const week = useMemo(() => weekDots(home, personal), [home, personal]), day = useMemo(() => onThisDay(home), [home]);
  if (!week && !day) return null;
  return <MTile className="hm-pair" {...arrive}><div className="hm-pair-in"><Week /><Anniversary /></div></MTile>;
}

// The memory edition: where you left off (a strip across the top), what was kept, how the brain grew, the people, the week, this day in an earlier year and the ideas that came back. A tile with nothing
// to say is not drawn, so a new vault shows the first steps (Start) and one quiet line; the line hides itself (home.css) as soon as one tile is drawn.
function Memory() {
  return (
    <>
      <div className="hm-bento" data-edition="memory">
        <Pickup />
        <JustKept list />
        <Grew />
        <People />
        <Pair />
        <Back />
      </div>
      <p className="hm-quiet">{t('What you keep will show up here.')}</p>
    </>
  );
}

function Body() {
  const c = useCtx();
  const first = useFirstRun(), settled = useSettled(), root = useRef<HTMLDivElement>(null);
  useLaunch(root);
  return (
    <SettledProvider value={settled}>
      <div className="hm" id="home" ref={root}>
        {c.live && <Needs />}
        {first === 'steps' && <Start />}
        {c.studies ? <Student /> : <Memory />}
        {first === 'cli' && <Start quiet />}
        {c.live && typeof c.home.no_backup === 'string' && <p className="hm-need-line hm-backup">{t('No backup yet.')} <code>{c.home.no_backup}</code></p>}
      </div>
    </SettledProvider>
  );
}

/** Home: the page body. The greeting and the line under it are the page head (Lead.tsx, with App.tsx's PageHead); the dock is HomeDock.tsx. */
export default function Home() {
  const home = useHome();
  return home ? <CtxProvider home={home}><Body /></CtxProvider> : null;
}
