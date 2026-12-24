import { ChevronDown, ChevronUp } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import { toast } from '../../feedback';
import { Btn, Chip, Icon } from '../../kit';
import { langOf, t, tn } from '../../i18n';
import { useStore } from '../../store';
import { shownTitle } from '../../titleText';
import { dapi } from '../api';
import { LIVE } from '../mode';
import { pollNow } from '../store';
import type { BrainData } from './data';
import { countOf, firstRail, hasRails, RAILS, slugWords, visibleRails, type Rail, type RailsData } from './railRows';
import { bk, pick } from './store';

// The rails: what to look at, in five short lists beside the stage (dashboard/rails.py makes them, capped, from the pages: nothing is stored). This week names the topics that turned
// most, Orphans the notes with no link (with a suggested one, and "Link it" writes it after one click, never on its own), Gaps two topics that share a tag with no link between them,
// Due the concepts to review, and Wanted the pages that notes link to and nobody has written (a "?" on a note's reading). A row picks its page or topic on the stage.
// Every title is a note's own text, shown as text. Topics hidden for a shared screen are not in any list.
const OPEN = 'keepfold.brain.rails'; // '1' open, '0' folded; unset: open on a wide window
const WIDE = 1280;
const openAtStart = () => { try { const v = localStorage.getItem(OPEN); return v === null ? window.innerWidth >= WIDE : v === '1'; } catch { return window.innerWidth >= WIDE; } };
const WORD: Record<Rail, () => string> = { week: () => t('This week'), orphans: () => t('Orphans'), gaps: () => t('Gaps'), due: () => t('Due'), wanted: () => t('Wanted') };
const EMPTY: Record<Rail, () => string> = {
  week: () => t('No topic changed this week.'), orphans: () => t('Every note is linked to another.'), gaps: () => t('No two topics are missing a link.'),
  due: () => t('Nothing is due to review.'), wanted: () => t('No page is wanted by two notes.'),
};

const Name = ({ text, onClick }: { text: string; onClick: () => void }) => (
  <button type="button" className="bk-rail-name" onClick={onClick}><span lang={langOf(text)}>{text}</span></button>
);

export default function Rails({ D }: { D: BrainData }) {
  const { hide } = useStore(bk);
  const raw = D.m.home.rails as unknown;
  const rails = useMemo(() => (hasRails(raw) ? visibleRails(raw, (id) => { const p = D.m.pages.get(id); return p ? p.cluster ?? '' : undefined; }, hide) : null), [raw, D, hide]);
  const [open, setOpen] = useState(openAtStart), [pickedRail, setRail] = useState<Rail | null>(null);
  if (!rails) return null;
  const rail = pickedRail ?? firstRail(rails);
  const fold = (v: boolean) => { setOpen(v); try { localStorage.setItem(OPEN, v ? '1' : '0'); } catch { /* not kept */ } };
  const go = (sel: Parameters<typeof pick>[0]) => { pick(sel); if (window.innerWidth < WIDE) setOpen(false); }; // a narrow window: the card needs the room
  return (
    <aside className="bk-rails k-tile" aria-label={t('What to look at')} data-folded={open ? undefined : ''}>
      <Chip className="bk-rails-toggle" aria-expanded={open} aria-controls="bk-rails-body" onClick={() => fold(!open)}>{t('What to look at')}<Icon icon={open ? ChevronUp : ChevronDown} size={14} /></Chip>
      <div id="bk-rails-body" className="bk-rails-body" hidden={!open}>
        <div className="bk-rails-tabs" role="group" aria-label={t('Lists')}>
          {RAILS.map((id) => <Chip key={id} selected={rail === id} onClick={() => setRail(id)}>{WORD[id]()}{id !== 'week' && countOf(rails, id) > 0 && <em>{countOf(rails, id)}</em>}</Chip>)}
        </div>
        <Rows D={D} rails={rails} rail={rail} go={go} />
      </div>
    </aside>
  );
}

const titleOf = (D: BrainData, id: string) => shownTitle(D.m.pages.get(id)?.title ?? id);
const topicOf = (D: BrainData, id: string) => D.m.clusters.get(id)?.title ?? id;

function Rows({ D, rails, rail, go }: { D: BrainData; rails: RailsData; rail: Rail; go: (sel: Parameters<typeof pick>[0]) => void }) {
  const page = (id: string) => go({ kind: 'page', id }), topic = (id: string) => go({ kind: 'cluster', id });
  const rows: ReactNode[] = [];
  if (rail === 'week') {
    for (const w of rails.week) rows.push(<li key={w.c}><Name text={topicOf(D, w.c)} onClick={() => topic(w.c)} /><em>{tn(w.n, '{n} page changed', '{n} pages changed')}</em></li>);
  } else if (rail === 'orphans') {
    for (const o of rails.orphans.rows) rows.push(<li key={o.id}><Name text={titleOf(D, o.id)} onClick={() => page(o.id)} />{o.to && <LinkIt D={D} from={o.id} to={o.to} />}</li>);
  } else if (rail === 'gaps') {
    for (const g of rails.gaps.rows) rows.push(<li key={g.a + g.b}><Gap D={D} a={g.a} b={g.b} tag={g.tag} topic={topic} /></li>);
  } else if (rail === 'due') {
    for (const d of rails.due.rows) rows.push(<li key={d.id}><Name text={titleOf(D, d.id)} onClick={() => page(d.id)} /></li>);
  } else {
    for (const s of rails.stubs.rows) rows.push(<li key={s.id}><b className="bk-rail-q" aria-hidden="true">?</b><Name text={slugWords(s.id)} onClick={() => page(s.by[0])} /><em>{tn(s.n, 'linked from {n} note', 'linked from {n} notes')}</em></li>);
  }
  return rows.length ? <ul className="bk-rail-list" key={rail}>{rows}</ul> : <p className="bk-note">{EMPTY[rail]()}</p>;
}

/** The suggested link of an orphan, and the one click that writes it (the app adds `- [[page]]` under the note's Links). Live only: a snapshot cannot write. */
function LinkIt({ D, from, to }: { D: BrainData; from: string; to: string }) {
  const [done, setDone] = useState(false), name = titleOf(D, to);
  const write = async () => {
    try {
      await dapi('/api/brain/link', { from, to });
      setDone(true);
      toast.ok(t('Linked to {title}.', { title: name }));
      pollNow();
    } catch (e) {
      toast.error((e as Error).message);
      throw e;
    }
  };
  return (
    <span className="bk-rail-sub">
      <span lang={langOf(name)}>{t('Could link to {title}', { title: name })}</span>
      {LIVE && <Btn sm onClick={done ? undefined : write} aria-disabled={done || undefined}>{done ? t('Linked') : t('Link it')}</Btn>}
    </span>
  );
}

/** Two topics that share a tag with no link between them, and the question for the ask bar (it fills the box and sends nothing). */
function Gap({ D, a, b, tag, topic }: { D: BrainData; a: string; b: string; tag: string; topic: (id: string) => void }) {
  const A = topicOf(D, a), B = topicOf(D, b);
  return (
    <>
      <span className="bk-rail-pair"><Name text={A} onClick={() => topic(a)} /><span aria-hidden="true">↔</span><Name text={B} onClick={() => topic(b)} /></span>
      <span className="bk-rail-sub">
        <span lang={langOf(tag)}>#{tag}</span>
        {LIVE && <Btn sm onClick={() => document.dispatchEvent(new CustomEvent('kf:quick-chat-fill', { detail: t('What connects {a} and {b}?', { a: A, b: B }) }))}>{t('What connects these?')}</Btn>}
      </span>
    </>
  );
}
