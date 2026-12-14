import { useRef, useState, type ReactNode } from 'react';
import { Board } from '../../Board';
import { DashRow, Empty, LifecycleChip, More } from './ui';
import { useCtx } from './ctx';
import { feedItems, feedKey, fmtDay, fmtMonth, hhmm, isDay, loopPrompt } from './model';

/* eslint-disable @typescript-eslint/no-explicit-any */
// Home's plain boards: a title, rows (at most as many as today), one empty sentence, a link to the rest.
export function BoardList({ id, title, rows, cap, empty, cleared, more }: {
  id: string; title: string; rows: ReactNode[]; cap: number; empty: string; cleared?: string; more?: { where: string; section: 'study' | 'ideas' | 'library' | 'timeline' };
}) {
  const had = useRef(false); // rows were here and are gone: the quiet line, not the first-use one
  if (rows.length) had.current = true;
  return (
    <Board id={id} title={title}>
      {!rows.length && <Empty>{had.current && cleared ? cleared : empty}</Empty>}
      {rows.slice(0, cap)}
      {more && rows.length > cap && <More n={rows.length - cap} where={more.where} section={more.section} />}
    </Board>
  );
}

const LOOP_CODE: Record<string, string> = { commitment: 'Commitment', question: 'Question', idea: 'Idea' };
const Kind = ({ children }: { children: ReactNode }) => <span className="kind">{children}</span>;
// the sub line: each part its own span (a gap between them, no dot)
const Sub = ({ bits }: { bits: (string | false | null | undefined)[] }) => <>{bits.filter(Boolean).map((b, i) => <span key={i} className="sub-bit">{b}</span>)}</>;

export function LoopsBoard() {
  const { home } = useCtx();
  const rows = (home.loops || []).map((l: any) => (
    <DashRow key={l.id} id={l.id} title={l.title} brainId={l.id} prompt={loopPrompt(l.id)}
      left={<Kind>{LOOP_CODE[l.loop_type] || (l.loop_type ? String(l.loop_type) : 'Loop')}</Kind>}
      sub={<Sub bits={[l.created && 'since ' + fmtDay(l.created), l.due && 'due ' + fmtDay(l.due), l.summary]} />} />
  ));
  return <BoardList id="b-loops" title="Open loops" rows={rows} cap={5} empty="No open loops. Say 'remind me to…' in any Claude chat." more={{ where: 'Ideas', section: 'ideas' }} />;
}

export function BackBoard() {
  const { home, byId } = useCtx();
  const when = (id: string) => { const p = byId.get(id), d = p && (p.date || p.updated); return isDay(d) ? 'from ' + fmtMonth(d) : ''; };
  const rows = (home.resurface || []).map((r: any) => (
    <DashRow key={r.id} id={r.id} title={r.title} brainId={r.id} prompt={`/keepfold about ${r.id}`}
      left={<Kind>{KIND_WORD[r.kind] || r.kind}</Kind>} sub={<Sub bits={[when(r.id), r.summary]} />} />
  ));
  return <BoardList id="b-back" title="Back on your mind" rows={rows} cap={3} more={{ where: 'Ideas', section: 'ideas' }}
    empty="Nothing coming back today. Old ideas and decisions return here when they are due another look." />;
}
export const KIND_WORD: Record<string, string> = { concept: 'Concept', domain: 'Domain', area: 'Area', project: 'Project', resource: 'Resource', note: 'Note', decision: 'Decision',
  journal: 'Journal', me: 'About me', mistake: 'Mistake', problem: 'Problem', assessment: 'Assessment', application: 'Application', track: 'Track', session: 'Session', loop: 'Loop', person: 'Person' };

// Personal and Business: People, Recent AI chats, Journal, built from the pages and the week's feed
const week = (home: any, kind: string) => [...(home.feed?.today || []), ...(home.feed?.week || [])].filter((i: any) => i.kind === kind);
const feedRow = (i: any, n: number) => <DashRow key={n} id={i.id} title={i.title} sub={<Sub bits={[fmtDay(i.day), i.detail]} />} />;
export function PeopleBoard() {
  const { home } = useCtx();
  const people = home.pages.filter((p) => p.kind === 'person').sort((a, c) => String(c.updated || '').localeCompare(String(a.updated || '')));
  const rows = people.map((p) => <DashRow key={p.id} id={p.id} title={p.title} sub={p.summary || ''} brainId={p.id} />);
  return <BoardList id="b-people" title="People" rows={rows} cap={5} more={{ where: 'Library', section: 'library' }}
    empty="No people to show. People pages stay private unless a page says private: false." />;
}
export function ChatsBoard() {
  const { home } = useCtx();
  return <BoardList id="b-chats" title="Recent AI chats" rows={week(home, 'chat').map(feedRow)} cap={5} more={{ where: 'Timeline', section: 'timeline' }}
    empty="No AI chats saved this week. Chats you import or save show up here." />;
}
export function JournalBoard() {
  const { home } = useCtx();
  return <BoardList id="b-journal" title="Journal" rows={week(home, 'journal').map(feedRow)} cap={5} more={{ where: 'Timeline', section: 'timeline' }}
    empty="Nothing in your journal this week. Say 'add to my journal…' in any AI chat." />;
}

/* ---- the live feed: Today or This week, grouped by subject, newest first ---- */
type Range = 'today' | 'week';
const RANGES: [Range, string][] = [['today', 'Today'], ['week', 'This week']];

export function FeedBoard() {
  const { home, personal } = useCtx();
  const [range, setRange] = useState<Range>('today');
  // an item is new when the previous data did not have it; the dot stays until the next data
  const seen = useRef<{ feed: unknown; keys: Set<string>; fresh: Set<string> } | null>(null);
  if (!seen.current || seen.current.feed !== home.feed) {
    const keys = new Set<string>(home.feed ? [...(home.feed.today || []), ...(home.feed.week || [])].map(feedKey) : []);
    const prev = seen.current?.keys;
    seen.current = { feed: home.feed, keys, fresh: new Set(prev ? [...keys].filter((k) => !prev.has(k)) : []) };
  }
  const fresh = seen.current!.fresh;
  const items = feedItems(home, range, personal);
  const out: ReactNode[] = [];
  let subj: string | null = null;
  items.forEach((i: any, n: number) => {
    const s = i.subject ? i.subject.id : '';
    if (s !== subj) {
      subj = s;
      out.push(<h3 key={'h' + n} className="feed-subj">{i.subject ? i.subject.title : 'Other'}</h3>);
    }
    const time = [range === 'today' ? '' : fmtDay(i.day), i.timed === false ? '' : hhmm(i.ts)].filter(Boolean).join(' ');
    out.push(
      <DashRow key={feedKey(i) + n} className={fresh.has(feedKey(i)) ? 'hrow-new' : undefined} id={i.id} title={i.title} sub={<>{i.detail}<LifecycleChip status={i.status} /></>}
        left={<>
          {fresh.has(feedKey(i)) && <><span className="dc-dot fresh-dot" aria-hidden="true" /><span className="visually-hidden">New</span></>}
          {time && <span className="ftime tabular">{time}</span>}
        </>} />,
    );
  });
  const group = (
    <div className="seg" role="radiogroup" aria-label="Feed range">
      {RANGES.map(([k, word]) => (
        <label key={k} className="seg-opt">
          <input type="radio" name="feed-range" value={k} checked={range === k} onChange={() => setRange(k)} />
          <span>{word}</span>
        </label>
      ))}
    </div>
  );
  return (
    <Board id="b-feed" title="Live feed" action={group}>
      {items.length ? out : <Empty mood="sleep">{`${range === 'today' ? 'Nothing yet today' : 'Nothing earlier this week'}. What you save, study and ask shows up here.`}</Empty>}
    </Board>
  );
}
