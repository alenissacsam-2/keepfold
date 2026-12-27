import { useEffect, useMemo, useState } from 'react';
import { useStore } from '../../store';
import { needsAnswered } from '../needs';
import { dapi } from '../api';
import { LIVE } from '../mode';
import { t } from '../../i18n';
import { CtxProvider, useCtx, useHome } from './ctx';
import { MTile, SettledProvider, useArrive, useSettled } from './arrive';
import Anniversary from './Anniversary';
import Asked from './Asked';
import Back from './Back';
import Due from './Due';
import Goals from './Goals';
import Grew from './Grew';
import JustKept from './Kept';
import Needs from './Needs';
import People, { usePeople } from './People';
import Pickup from './Pickup';
import ExportOffer from './ExportOffer';
import Start, { useStepsLeft } from './Start';
import Studying from './Studying';
import Tasks from './Tasks';
import Week from './Week';
import { dueWeek, keptItems, onThisDay, weekDots } from './glance';

// What leads the page. The student's, nothing planned and nothing ever checked: the first steps. The memory edition's, nothing imported: the first steps too, until three things
// are kept (the page then holds real content); after that only the command line stays, as one quiet row at the foot.
// A step leaves the strip as it is done (firstSteps.ts); with none left, or after the owner hid the strip, it is gone.
function useFirstRun(): 'steps' | 'cli' | null {
  const c = useCtx(), h = c.home, left = useStepsLeft();
  const kept = useMemo(() => (c.studies || h.imported ? 3 : keptItems(h, c.byId, 3).length), [c.studies, c.byId, h]);
  if (c.studies) return left.length > 0 && !!h.first_run && dueWeek(h, c.byId).count === 0 ? 'steps' : null;
  if (h.imported) return null;
  return kept < 3 && left.length ? 'steps' : 'cli';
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
        <Tasks />
        <Goals />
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
  const few = usePeople().shown.length <= 2; // one or two people: the tile is short, so the ideas go under it in the same column and nothing stretches
  return (
    <>
      <div className="hm-bento" data-edition="memory">
        <Pickup />
        <JustKept list />
        <Grew />
        {few ? <div className="hm-stack"><People /><Back /></div> : <People />}
        <Pair />
        <Goals />
        {!few && <Back />}
      </div>
      <p className="hm-quiet">{t('What you keep will show up here.')}</p>
    </>
  );
}

// The first draw waits for the Needs you answer (at most HOLD_MS): the card pushes every tile down, so tiles drawn before it would draw, then glide. Only the page's first Home, only live.
const HOLD_MS = 300;
function useHold(live: boolean): boolean {
  const answered = useStore(needsAnswered).done, [late, setLate] = useState(false);
  useEffect(() => {
    if (!live || answered) return;
    const id = setTimeout(() => setLate(true), HOLD_MS);
    return () => clearTimeout(id);
  }, [live, answered]);
  return live && !answered && !late;
}

function Body() {
  const c = useCtx();
  const held = useHold(c.live), ready = !held;
  const first = useFirstRun(), left = useStepsLeft(), settled = useSettled(ready);
  const [engaged, setEngaged] = useState(false); // the export card is mid-import or asking its question: it stays even after the import step has left the strip
  const watching = c.live && ((first === 'steps' && left.includes('import')) || engaged);
  return (
    <SettledProvider value={settled}>
      <div className="hm" id="home">
        {c.live && <Needs />}
        {!held && (
          <>
            {watching && <ExportOffer onEngage={setEngaged} />}
            {first === 'steps' && <Start left={left} />}
            {c.studies ? <Student /> : <Memory />}
            {first === 'cli' && <Start quiet />}
            {c.live && typeof c.home.no_backup === 'string' && <p className="hm-need-line hm-backup">{t('No backup yet.')} <code>{c.home.no_backup}</code></p>}
          </>
        )}
      </div>
    </SettledProvider>
  );
}

/** Home: the page body. The greeting and the line under it are the page head (Lead.tsx, with App.tsx's PageHead); the dock is HomeDock.tsx. */
/** The quick capture key is held by another app (desktop app only): Home says so once, with the fix one link away. */
function HotkeyTaken() {
  const [hk, setHk] = useState<{ key: string; taken?: boolean; choices: { key: string; label: string }[] } | null>(null);
  useEffect(() => {
    if (!LIVE) return;
    let live = true;
    dapi<{ key: string; taken?: boolean; choices: { key: string; label: string }[] }>('/api/app/hotkey').then((d) => live && setHk(d), () => {});
    return () => { live = false; };
  }, []);
  if (!hk?.taken) return null;
  const label = hk.choices.find((c) => c.key === hk.key)?.label ?? hk.key;
  return (
    <p className="hm-quiet" role="status">
      {t('{key} is taken by another app. Pick another.', { key: label })} <a href="#settings/appearance">{t('Change it')}</a>
    </p>
  );
}

export default function Home() {
  const home = useHome();
  return home ? <><HotkeyTaken /><CtxProvider home={home}><Body /></CtxProvider></> : null;
}
