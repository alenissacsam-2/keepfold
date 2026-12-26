import { useEffect, useRef, type ReactNode } from 'react';
import { Plus } from 'lucide-react';
import { Btn, Tile } from '../../kit';
import { useHtmlFlag, useMedia } from '../../hooks';
import { t } from '../../i18n';
import { useStore } from '../../store';
import BackLink from '../../shell/BackLink';
import PageHead from '../../shell/PageHead';
import Dock from '../../shell/Dock';
import { copyText } from '../copy';
import { todayOf } from '../home/model';
import { LIVE } from '../mode';
import { PrivateToggle } from '../Notices';
import { route } from '../route';
import { dash, type Home, type PathRow } from '../store';
import { explainItems, honestyOf, openMistakes } from './model';
import PathCard from './PathCard';
import PathDetail from './PathDetail';
import { pathsOf } from './paths';
import { detailLead, isEnded, overviewLead, pathTitle } from './pathwords';
import { NewPathDialog, startPath } from './NewPath';
import SpotCheck from './SpotCheck';
import StartReview from './StartReview';
import { ExplainTile, HonestyTile, MistakesTile, WeekTile } from './Tiles';
import './study.css';

// The Study page (students only), organised by learning path. The overview lists the paths as cards (each a link to #study/<id>)
// and, under them, the tiles about the learner as a whole; a path's own page is PathDetail. Every number is a fold of the dashboard
// data. Its actions copy a prompt for Claude (the learner's chat), or keep a thought through the dock; the one call of its own is the review (Review.tsx, live only).

/** The home data, the path the address names (null on the overview or when no path has that id) and the paths. */
function useStudy() {
  const home = useStore(dash).home, sub = useStore(route).sub;
  const paths = home ? pathsOf(home) : [];
  return { home, paths, open: (sub && paths.find((p) => p.id === sub)) || null, sub };
}

/** The page head: the overview's title and one line, or the open path's. The detail's back link comes first in the panel, so it is the first stop. */
export function StudyHead() {
  const { home, paths, open } = useStudy();
  if (!home) return null;
  return (
    <PageHead
      id="h-study" back={open ? <BackLink href="#study">{t('Study')}</BackLink> : undefined} title={open ? pathTitle(open) : t('Study')} lead={open ? detailLead(open) : overviewLead(paths)}
      lock={<PrivateToggle />}
    />
  );
}

/** No path yet: three ways to start, each a prompt to paste in Claude. */
function NoPath() {
  return (
    <Tile as="section" className="st4-tile st4-none-yet" aria-labelledby="st4-none-h">
      <h2 id="st4-none-h" className="t-title">{t('Start a path')}</h2>
      {!LIVE && <p className="t-soft">{t('Each button copies a prompt. Paste it in Claude to begin.')}</p>}
      <div className="st4-start-btns">
        <Btn variant="primary" onClick={() => startPath('placement', '/keepfold plan placement')} data-sound="keep">{t('Start placement prep')}</Btn>
        <Btn variant="secondary" onClick={() => startPath('plan', '/keepfold plan syllabus')} data-sound="keep">{t('Follow a syllabus')}</Btn>
        <Btn variant="secondary" onClick={() => startPath('plan', '/keepfold plan')} data-sound="keep">{t('Learn something new')}</Btn>
      </div>
    </Tile>
  );
}

/** On a phone the tiles about the learner fold into rows (the summary is the title); elsewhere they are the tiles themselves. */
function Fold({ label, n, children }: { label: string; n?: number; children: ReactNode }) {
  const phone = useMedia('(max-width: 559.98px)');
  if (!phone) return <>{children}</>;
  return <details className="st4-fold"><summary>{label}{n ? <span className="t-data st4-fold-n"> ({n})</span> : null}</summary>{children}</details>;
}

function Overview({ h, paths }: { h: Home; paths: PathRow[] }) {
  const explain = explainItems(h).length, today = todayOf(h), honest = honestyOf(h);
  return (
    <>
      <section className="st4-paths" aria-labelledby="st4-paths-h">
        {paths.some((p) => !isEnded(p)) && <div className="st4-review"><StartReview className="st4-go" /></div>}
        <h2 id="st4-paths-h" className="t-label">{t('Your paths')}</h2>
        {paths.length
          ? (
            <>
              <ul className="st4-path-list">{paths.map((p) => <PathCard key={p.id} p={p} today={today} />)}</ul>
              <Btn variant="secondary" className="st4-new" onClick={() => startPath('plan', '/keepfold plan')} data-sound="keep"><Plus size={16} aria-hidden="true" />{t('Start a new path')}</Btn>
            </>
          )
          : <NoPath />}
      </section>
      <SpotCheck />
      <div className="st4-cross">
        {explain > 0 && <Fold label={t('To explain back')} n={explain}><ExplainTile h={h} /></Fold>}
        <Fold label={t('Mistakes to retry')} n={openMistakes(h).length}><MistakesTile h={h} /></Fold>
        <Fold label={t('This week')}><WeekTile days={h.history?.days} today={today} title={t('This week')} /></Fold>
        {(honest.forecast || honest.offload) && <Fold label={t('Reality check')}><HonestyTile h={h} /></Fold>}
      </div>
    </>
  );
}

/** The body: the overview, or the page of the path the address names. A move between the two puts focus on the heading, as a new page would. */
export default function Study() {
  const { home, paths, open, sub } = useStudy();
  const seen = useRef(sub);
  useEffect(() => {
    if (seen.current === sub) return;
    seen.current = sub;
    document.getElementById('h-study')?.focus();
  }, [sub]);
  if (!home) return null;
  return (
    <>
      {open ? <PathDetail key={open.id} h={home} p={open} /> : <Overview h={home} paths={paths} />}
      <NewPathDialog />
    </>
  );
}

/** The dock: Enter copies the question as a prompt for Claude (the study happens in the learner's chat); Ctrl Enter keeps the thought. */
export function StudyDock({ onKeep }: { onKeep: (text: string) => Promise<void> }) {
  useHtmlFlag('docked'); // shell.css: the page leaves room for the dock
  return (
    <Dock
      placeholder={t('Ask for a quiz, or explain a topic back')} hint="copies" onKeep={onKeep}
      onAsk={(typed) => {
        const text = typed.startsWith('/') ? typed : '/keepfold ' + typed; // the person's own words, after the command that starts the skill
        return copyText(text);
      }}
    />
  );
}
