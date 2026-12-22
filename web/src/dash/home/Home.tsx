import { useMemo } from 'react';
import * as m from 'motion/react-m';
import { t } from '../../i18n';
import { CtxProvider, useCtx, useHome } from './ctx';
import { MTile, SettledProvider, useArrive, useSettled } from './arrive';
import Anniversary from './Anniversary';
import Asked from './Asked';
import Back from './Back';
import Due from './Due';
import Grew from './Grew';
import JustKept from './Kept';
import Needs from './Needs';
import People from './People';
import Start from './Start';
import Studying from './Studying';
import Week from './Week';
import { dueWeek, onThisDay, weekDots } from './glance';

// Nothing planned and nothing ever checked, or (memory edition) nothing imported: the first steps lead the page.
function useFirstRun() {
  const c = useCtx(), h = c.home;
  if (c.studies) return !!h.first_run && dueWeek(h, c.byId).count === 0;
  return !h.imported;
}

// The student edition: Needs you, then a bento of what is due (the tall tile at the left, holding the one filled button), beside it what was just
// kept, how the brain grew and the plans going at once; under it the people, what AI apps asked, the week and the ideas that came back.
// A tile with nothing to say is not drawn, and the ones left share the row (home.css), so no cell is empty.
function Student() {
  const live = useCtx().live;
  return (
    <>
      <div className="hm-bento" data-edition="student">
        <Due />
        <m.div layout="position" className="hm-rest">
          <JustKept />
          <Grew />
          <Studying />
        </m.div>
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

// This week beside On this day, one tile; a half with nothing to show leaves the other the whole tile (none at all for the student).
function Pair() {
  const { home, personal, studies } = useCtx();
  const arrive = useArrive();
  const week = useMemo(() => weekDots(home, personal), [home, personal]), day = useMemo(() => onThisDay(home), [home]);
  if (studies && !week && !day) return null;
  return <MTile className="hm-pair" {...arrive}><Week /><Anniversary /></MTile>;
}

// The memory edition: what was kept, how the brain grew, the people, the week, this day in an earlier year and the ideas that came back.
function Memory() {
  return (
    <div className="hm-bento" data-edition="memory">
      <JustKept list />
      <Grew />
      <People />
      <Pair />
      <Back />
    </div>
  );
}

function Body() {
  const c = useCtx();
  const first = useFirstRun(), settled = useSettled();
  return (
    <SettledProvider value={settled}>
      <div className="hm" id="home">
        {c.live && <Needs />}
        {first && <Start />}
        {c.studies ? <Student /> : <Memory />}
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
