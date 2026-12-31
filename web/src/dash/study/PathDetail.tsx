import { useEffect, useState, type ReactNode } from 'react';
import { Btn, Ring, Seg, State, Tile } from '../../kit';
import { useMedia } from '../../hooks';
import { t, tn } from '../../i18n';
import Tip from '../../Tip';
import { copyText } from '../copy';
import { STATE_SHAPE, STATE_WORD, stateHint, stateWord, todayOf } from '../home/model';
import { readerBus } from '../reader/bus';
import type { Home, PathRow } from '../store';
import Gauge from './Gauge';
import MockTimer from './MockTimer';
import { SEGMENTS } from './model';
import { STATES, companiesOf, stageOf, countsLine, coursesOf, pathConcepts, sheetBars, whereYouAre, type CourseView } from './paths';
import { dayWord, inDays, isEnded, nextTest, shortDay, stageWord, stepsTicked, testName, whereLine } from './pathwords';
import StartReview from './StartReview';
import { Label, WeekTile } from './Tiles';
import UnsureTile, { UnsureControl } from './Unsure';
import { loadUnsure } from './unsureStore';

/* eslint-disable @typescript-eslint/no-explicit-any */
// One learning path's page (#study/<id>): the readiness gauge, where the person is, for coursework the courses, the phases, for placement the companies, and
// the path's concepts. Every number is a fold of the dashboard's `paths` row and graph. Its actions copy a prompt for Claude.
// Under 560 px a Seg picks one of Courses, Phases, Companies and Concepts; above, all of them stand one under another.

type Test = NonNullable<PathRow['tests']>[number];
const pctOf = (x?: Test['readiness']) => (!x?.total ? null : x.share != null ? Math.round(100 * x.share) : Math.round((100 * x.solid) / x.total));

function GaugeTile({ p }: { p: PathRow }) {
  const c = countsLine(p), solid = c.parts.find((x) => x.state === 'solid')?.n ?? 0, practiced = c.parts.find((x) => x.state === 'practiced')?.n ?? 0;
  if (!c.total) return null; // the Concepts tile below already says so
  return (
    <Tile as="section" className="st4-tile st4-gauge" data-k="gauge" aria-labelledby="st4-g-h">
      <Gauge big={c.solidPct} unit="%" lit={Math.round((SEGMENTS * c.solidPct) / 100)} label={t('{pct}% solid', { pct: c.solidPct })} word={t('solid')} />
      <div className="st4-trend">
        <h2 id="st4-g-h" className="t-title st4-head">{practiced ? t('{solid} of {total} concepts solid, {practiced} practiced', { solid, total: c.total, practiced }) : t('{solid} of {total} concepts solid', { solid, total: c.total })}</h2>
        <div className="st4-start"><StartReview size="lg" className="st4-go" /></div>
      </div>
    </Tile>
  );
}

function WhereTile({ p, today }: { p: PathRow; today: string }) {
  const w = whereYouAre(p), test = nextTest(p.tests), line = whereLine(p);
  const total = w.phase ? w.phase.done + w.phase.left : 0, pct = pctOf(test?.readiness);
  const bare = !isEnded(p) && w.phase && !total ? w.phase : null; // a going phase with no steps: the one place a prompt adds them
  return (
    <Tile as="section" className="st4-tile st4-where" data-k="where" aria-labelledby="st4-w-h">
      <h2 id="st4-w-h" className="t-label">{t('Where you are')}</h2>
      {line && <p className="st4-where-main t-title" data-user-content>{line}</p>}
      {w.step && !isEnded(p) && (
        <p data-user-content>
          {t('Next step: {step}', { step: w.step })}
          {w.phase!.left > 1 && <span className="t-soft"> · {tn(w.phase!.left - 1, '{n} more step', '{n} more steps')}</span>}
        </p>
      )}
      {bare && <p className="t-soft">{t('Steps come from your chats.')}</p>}
      {test && !isEnded(p) && (
        <p data-user-content>{pct == null ? t('Next test: {name} {when}', { name: testName(test), when: inDays(test.days_left!) }) : t('Next test: {name} {when}, {pct}% ready', { name: testName(test), when: inDays(test.days_left!), pct })}</p>
      )}
      <p className="t-soft">
        {p.last_day ? t('Last studied {day}', { day: dayWord(p.last_day, today) }) : t('Not studied yet')}
        {!!p.due && <> · <b className="st4-due">{t('{n} due now', { n: p.due })}</b></>}
      </p>
      {bare && <Btn variant="secondary" className="st4-add" onClick={() => void copyText(`/keepfold plan ${bare.id}`)} data-sound="keep">{t('Copy a prompt to add the steps')}</Btn>}
    </Tile>
  );
}

/** One display-only line of a list: a label, a detail under it, and a value and actions at the right. (The kit's Row is for settings and brings a checkbox and tooltips into the page.) */
function Line({ label, detail, value, actions }: { label: ReactNode; detail?: ReactNode; value?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="st4-line">
      <div className="st4-line-l">{label}</div>
      {detail && <div className="st4-line-d">{detail}</div>}
      {(value || actions) && <div className="st4-line-s">{value && <span className="st4-line-v">{value}</span>}{actions}</div>}
    </div>
  );
}

/** The problem sheet under a phase: one line per topic, a small bar of its ticked problems. */
function SheetTopics({ sheet }: { sheet: NonNullable<ReturnType<typeof sheetBars>> }) {
  return (
    <ul className="st4-sheet" aria-label={t('Problems by topic')}>
      {sheet.topics.map((s) => (
        <li key={s.topic}>
          <span data-user-content>{s.topic}</span>
          <span className="st4-steps" role="img" aria-label={tn(s.total, '{done} of {n} problem', '{done} of {n} problems', { done: s.done })}><i style={{ width: `${s.pct}%` }} /></span>
          <span className="t-soft st4-sheet-n">{`${s.done}/${s.total}`}</span>
        </li>
      ))}
    </ul>
  );
}

function Phases({ p }: { p: PathRow }) {
  const now = p.current?.phase;
  // done with steps still open: it ended, it was not completed
  const word = (x: PathRow['phases'][number]) => (x.status === 'done' ? (x.left > 0 ? (x.ended ? t('Ended {day}', { day: shortDay(x.ended) }) : t('Ended')) : x.ended ? t('Done {day}', { day: shortDay(x.ended) }) : t('Done')) : x.status === 'dropped' ? (x.ended ? t('Dropped {day}', { day: shortDay(x.ended) }) : t('Dropped')) : x.id === now ? t('Now') : t('Active'));
  const counts = (x: PathRow['phases'][number], sheet: ReturnType<typeof sheetBars>) => (sheet ? tn(sheet.total, '{done} of {n} problem', '{done} of {n} problems', { done: sheet.done }) : x.done + x.left ? stepsTicked(x.done, x.done + x.left) : t('No steps yet'));
  return (
    <Tile as="section" className="st4-tile st4-flush st4-phases" data-k="phases" aria-labelledby="st4-p-h">
      <div className="st4-pad"><h2 id="st4-p-h" className="t-label">{t('Phases')}</h2></div>
      {p.phases.length
        ? (
          <ol>
            {p.phases.map((x, i) => {
              const sheet = sheetBars(x), topics = sheet && sheet.topics.length ? <SheetTopics sheet={sheet} /> : null;
              const n = <span className="st4-n" aria-hidden="true">{i + 1}</span>;
              if (x.status !== 'active') {
                // an ended phase is one line, "Ended 5 Dec · 31 of 74 problems"; its topics open under it
                const head = <>{n}<span data-user-content>{x.title}</span><span className="t-soft st4-endph-s">{[word(x), counts(x, sheet)].join(' · ')}</span></>;
                return <li key={x.id}>{topics ? <details className="st4-endph"><summary className="st4-endph-h">{head}</summary>{topics}</details> : <div className="st4-endph-h">{head}</div>}</li>;
              }
              return (
                <li key={x.id}>
                  <Line label={<>{n}<span data-user-content>{x.title}</span></>} detail={<span data-user-content>{[x.section, counts(x, sheet)].filter(Boolean).join(' · ')}</span>} value={word(x)} />
                  {topics}
                </li>
              );
            })}
          </ol>
        )
        : (
          <div className="st4-pad st4-nosprint">
            {p.kind === 'placement' && <p className="soft">{t('No sprint yet')}.</p>}
            <Btn variant="secondary" onClick={() => void copyText('/keepfold plan placement')} data-sound="keep">{t('Copy a prompt to add the steps')}</Btn>
          </div>
        )}
    </Tile>
  );
}

type Company = NonNullable<PathRow['companies']>[number];
type Round = NonNullable<Company['rounds']>[number];
/** One round in words: its kind, then when it is, or where its result stands (one vocabulary: Passed, Not cleared, Waiting for result). */
function roundWord(r: Round): string {
  const kind = r.kind === 'oa' || r.kind === 'online assessment' ? 'OA' : r.kind ? r.kind[0].toUpperCase() + r.kind.slice(1) : t('Round');
  if (r.status === 'upcoming') return r.days_left == null ? kind : t('{kind} {when}', { kind, when: inDays(r.days_left) });
  return t('{kind}: {result}', { kind, result: r.status === 'waiting' ? t('Waiting for result') : r.outcome === 'pass' ? t('Passed') : t('Not cleared') });
}
const ASKED = 6; // concept names a company row shows before "+N more"
/** The concepts a company's rounds asked: the first few, the rest behind a toggle. */
function Asked({ topics }: { topics: string[] }) {
  const [all, setAll] = useState(false), more = topics.length - ASKED;
  return (
    <span className="st4-asked">
      <span className="t-soft" data-user-content>{t('Asked: {topics}', { topics: (all ? topics : topics.slice(0, ASKED)).join(', ') })}</span>
      {more > 0 && <> <button type="button" className="st4-more" aria-expanded={all} onClick={() => setAll(!all)}>{all ? t('Show fewer') : t('+{n} more', { n: more })}</button></>}
    </span>
  );
}
/** The last note, two lines; a tap opens the rest. The full text is in the tip (kit Tip, which opens on focus too). */
function LastNote({ note }: { note: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Tip label={note}>
      <button type="button" className="t-soft st4-note" data-user-content aria-expanded={open} onClick={() => setOpen(!open)}>{t('Last note: {note}', { note })}</button>
    </Tip>
  );
}
/** What the company's rounds, asked topics and last note say, one line each (the student's text is plain and marked). */
function companyDetail({ c, count }: { c: Company; count: string }) {
  const rounds = c.rounds ?? [], asked = c.asked ?? [];
  if (!count && !rounds.length && !asked.length && !c.last_note) return undefined;
  return (
    <span className="st4-course-d">
      {count && <span>{count}</span>}
      {rounds.length > 0 && <span>{rounds.map(roundWord).join(' · ')}</span>}
      {asked.length > 0 && <Asked topics={asked} />}
      {c.last_note && <LastNote note={c.last_note} />}
    </span>
  );
}
function CompanyRow({ c, tests }: { c: Company; tests: Map<string, Test> }) {
  const mine = c.tests.flatMap((id) => tests.get(id) ?? []), next = nextTest(mine), mock = next ?? mine[0];
  const stage = stageOf(c), pct = pctOf(next?.readiness), name = c.company || t('Company not recorded'), nameClass = c.company ? undefined : 't-soft';
  const detail = [c.applications.length > 1 ? tn(c.applications.length, '{n} application', '{n} applications') : '', c.concepts.length ? tn(c.concepts.length, '{n} concept', '{n} concepts') : ''].filter(Boolean).join(' · ');
  return (
    <Line
      label={<><span className={nameClass} data-user-content={c.company ? true : undefined}>{name}</span>{stage && <em className="st4-pill" data-stage={stage}>{stageWord(stage)}</em>}</>}
      detail={companyDetail({ c, count: detail })}
      value={next && !c.closed ? <span className="st4-cv"><span data-user-content>{t('{name} {when}', { name: testName(next), when: inDays(next.days_left!) })}</span>{pct != null && <Ring value={pct} size={30} label={t('{pct}% ready', { pct })} />}</span> : undefined}
      actions={mock && !c.closed ? <Btn variant="secondary" sm onClick={() => void copyText(`/keepfold mock ${mock.id}`)} aria-label={t('Copy mock prompt for {name}', { name })} data-sound="keep">{t('Copy mock prompt')}</Btn> : undefined}
    />
  );
}

function Companies({ p }: { p: PathRow }) {
  const g = companiesOf(p), tests = new Map((p.tests || []).map((x) => [x.id, x] as const));
  const list = (cs: Company[]) => <ul>{cs.map((c) => <li key={c.company || '-'}><CompanyRow c={c} tests={tests} /></li>)}</ul>;
  // what is ahead or open stays in view; what is over, or never started, folds away
  const shown: [keyof typeof g, string, boolean][] = [['upcoming', t('Upcoming'), true], ['waiting', t('Waiting for a result'), true], ['done', t('Done'), false], ['idle', t('Not applied'), false]];
  return (
    <Tile as="section" className="st4-tile st4-flush st4-comp" data-k="companies" aria-labelledby="st4-c-h">
      <div className="st4-pad"><h2 id="st4-c-h" className="t-label">{t('Companies')}</h2></div>
      {!(p.companies || []).length && <p className="t-soft st4-pad">{t('No applications yet.')}</p>}
      {shown.filter(([k]) => g[k].length > 0).map(([k, label, open]) => open
        ? <section key={k} className="st4-cgroup" aria-label={label}><h3 className="st4-cgroup-h t-label">{label}<span className="t-soft"> {g[k].length}</span></h3>{list(g[k])}</section>
        : <details key={k} className="st4-past"><summary>{label}<span className="t-soft"> {g[k].length}</span></summary>{list(g[k])}</details>)}
    </Tile>
  );
}

// ---- courses (a coursework path) ----

/** The attendance line against the 75% rule: the share, then what is left to miss or what to attend to be back at 75%. */
function attendanceLine(a: NonNullable<CourseView['attendance']>): string {
  const rest = a.need > 0 ? tn(a.need, 'Needs {n} class in a row to reach 75%', 'Needs {n} classes in a row to reach 75%') : a.miss > 0 ? t('Can miss {n} more', { n: a.miss }) : t('No class to spare');
  return a.pct == null ? '' : `${t('Attendance {pct}%', { pct: a.pct })} · ${rest}`;
}

function CourseRow({ c }: { c: CourseView }) {
  const att = c.attendance ? attendanceLine(c.attendance) : '', marks = c.marks.map((m) => `${m.title} ${m.text}`).join(' · ');
  const top = [c.credits == null ? '' : t('Credits: {n}', { n: c.credits }), att].filter(Boolean).join(' · ');
  return (
    <Line
      label={<><span data-user-content>{c.title}</span>{c.grade && <em className="st4-pill" data-user-content>{t('Grade {grade}', { grade: c.grade })}</em>}</>}
      detail={(top || marks) ? <span className="st4-course-d" data-user-content>{top && <span>{top}</span>}{marks && <span className="t-soft">{marks}</span>}</span> : undefined}
    />
  );
}

function Courses({ p }: { p: PathRow }) {
  const { sgpa, courses } = coursesOf(p);
  return (
    <Tile as="section" className="st4-tile st4-flush st4-courses" data-k="courses" aria-labelledby="st4-cs-h">
      <div className="st4-pad">
        <h2 id="st4-cs-h" className="t-label">{t('Courses')}</h2>
        {sgpa && <p className="t-title st4-sgpa">{t('SGPA {sgpa}', { sgpa })}</p>}
      </div>
      <ul>{courses.map((c) => <li key={c.id}><CourseRow c={c} /></li>)}</ul>
    </Tile>
  );
}

// ---- concepts ----

type View = 'topic' | 'left' | 'due';
const SHOWN = 12; // rows a list shows before its "Show all"
// Solid on AI grades alone is its own state here: Solid counts checked concepts only.
const stateOfNode = (c: any): string => (c.state === 'solid' && c.ai_only ? 'practiced' : c.state);
const stateCounts = (nodes: any[]) => STATES.map((state) => ({ state, n: nodes.filter((c) => stateOfNode(c) === state).length })).filter((x) => x.n > 0);

/** The path's concepts stacked by state in one bar; the words under it are its text equivalent. */
function Stack({ nodes }: { nodes: any[] }) {
  const parts = stateCounts(nodes);
  return (
    <span className="st4-stack" role="img" aria-label={parts.map((x) => `${x.n} ${(STATE_WORD[x.state] ?? x.state).toLowerCase()}`).join(', ')}>
      {parts.map((x) => <i key={x.state} data-s={x.state} style={{ flexGrow: x.n }} />)}
    </span>
  );
}

function ConceptRow({ c, today, known }: { c: any; today: string; known: boolean }) {
  const due = !c.next_due ? '' : String(c.next_due).slice(0, 10) <= today ? t('Due today') : t('Due {day}', { day: shortDay(c.next_due) });
  const inner = (
    <>
      <span className="st4-ctitle" data-user-content>{c.title}</span>
      <State s={STATE_SHAPE[c.state] ?? 'off'} word={stateWord(c)} hint={stateHint(c)} />
      <span className="st4-cdue t-data t-soft">{due}</span>
    </>
  );
  return (
    <li className="st4-cwrap">
      {known ? <button type="button" className="st4-crow" onClick={(e) => readerBus.open(c.id, e.currentTarget)}>{inner}</button> : <div className="st4-crow">{inner}</div>}
      <UnsureControl id={c.id} title={c.title} />
    </li>
  );
}

function Concepts({ h, p, today }: { h: Home; p: PathRow; today: string }) {
  const [view, setView] = useState<View>('topic'), [all, setAll] = useState(false);
  const nodes = pathConcepts(h, p), known = new Set(h.pages.map((x) => x.id));
  if (!nodes.length) return <Tile as="section" className="st4-tile st4-empty" data-k="concepts"><Label>{t('Concepts')}</Label><p className="t-soft st4-none">{t('No concepts yet. They show up here as you learn them.')}</p></Tile>;
  const row = (c: any) => <ConceptRow key={c.id} c={c} today={today} known={known.has(c.id)} />;
  const weak = (a: any, b: any) => (a.r ?? 0) - (b.r ?? 0) || String(a.title).localeCompare(String(b.title));
  const showAll = (n: number) => <Btn variant="ghost" sm className="st4-all" aria-expanded={all} onClick={() => setAll(!all)}>{all ? t('Show fewer') : t('Show all ({n})', { n })}</Btn>;
  let body: ReactNode, legendNode: ReactNode = null;
  if (view === 'topic') {
    const names = new Map(((h.graph?.nodes || []) as any[]).filter((n) => n.kind === 'domain').map((n) => [n.id, n.title as string]));
    const by = new Map<string, any[]>();
    for (const c of nodes) by.set(c.domain ?? '', [...(by.get(c.domain ?? '') ?? []), c]);
    const groups = [...by.entries()].sort((a, b) => b[1].length - a[1].length || String(names.get(a[0])).localeCompare(String(names.get(b[0]))));
    const legend = stateCounts(nodes);
    const more = groups.some(([, list]) => list.length > SHOWN);
    body = <>{groups.map(([id, list], i) => {
      const solid = list.filter((c) => stateOfNode(c) === 'solid').length, practiced = list.filter((c) => stateOfNode(c) === 'practiced').length;
      return (
        <details key={id} className="st4-group" open={i === 0 || undefined}>
          <summary>
            <span className="st4-gtitle" data-user-content>{names.get(id) ?? t('Other')}</span>
            <Stack nodes={list} />
            <span className="t-data t-soft st4-gsolid">{practiced ? t('{solid} of {total} solid, {practiced} practiced', { solid, total: list.length, practiced }) : t('{solid} of {total} solid', { solid, total: list.length })}</span>
          </summary>
          <ul>{[...list].sort(weak).slice(0, all ? undefined : SHOWN).map(row)}</ul>
        </details>
      );
    })}{more && showAll(nodes.length)}</>;
    legendNode = (
      <ul className="st4-legend" aria-hidden="true">
        {legend.map((x) => <li key={x.state}><i data-s={x.state} />{STATE_WORD[x.state] ?? x.state}</li>)}
      </ul>
    );
  } else {
    const list = (view === 'left' ? nodes.filter((c) => c.state !== 'solid').sort(weak) : nodes.filter((c) => c.next_due && String(c.next_due).slice(0, 10) <= today).sort((a, b) => String(a.next_due).localeCompare(String(b.next_due)) || weak(a, b)));
    body = list.length
      ? <><ul className="st4-clist">{(all ? list : list.slice(0, SHOWN)).map(row)}</ul>{list.length > SHOWN && showAll(list.length)}</>
      : <p className="t-soft st4-pad">{view === 'left' ? t('Every concept here is solid.') : t('Nothing is due to review.')}</p>;
  }
  return (
    <Tile as="section" className="st4-tile st4-flush st4-concepts" data-k="concepts" aria-labelledby="st4-k-h">
      <div className="st4-pad st4-khead">
        <h2 id="st4-k-h" className="t-label">{t('Concepts')}</h2>
        <Seg label={t('Show concepts')} value={view} onChange={(v) => { setView(v as View); setAll(false); }} items={[{ id: 'topic', label: t('By topic') }, { id: 'left', label: t('Left') }, { id: 'due', label: t('Due') }]} />
      </div>
      {legendNode}
      {body}
    </Tile>
  );
}

// ---- the page ----

type Sec = 'courses' | 'phases' | 'companies' | 'paper' | 'concepts';
export default function PathDetail({ h, p }: { h: Home; p: PathRow }) {
  const today = todayOf(h), phone = useMedia('(max-width: 559.98px)');
  const placement = p.kind === 'placement';
  const courses = p.kind === 'coursework' && coursesOf(p).courses.length > 0;
  const has: Sec[] = [...(courses ? ['courses' as const] : []), ...(p.phases.length || placement ? ['phases' as const] : []), ...(placement ? ['companies' as const] : []), ...(placement && p.mock?.sections.length ? ['paper' as const] : []), 'concepts'];
  const [pick, setPick] = useState<Sec>(has[0]);
  useEffect(() => { void loadUnsure(); }, [h]); // the dashboard data moved: a checked pass may have cleared a topic
  const on = (s: Sec) => has.includes(s) && (!phone || pick === s);
  return (
    <div className="st4-d">
      <div className="st4-d-top"><GaugeTile p={p} /><WhereTile p={p} today={today} /><UnsureTile concepts={p.concepts} /></div>
      {phone && has.length > 1 && (
        <Seg label={t('Show')} value={pick} onChange={(v) => setPick(v as Sec)} items={has.map((s) => ({ id: s, label: s === 'courses' ? t('Courses') : s === 'phases' ? t('Phases') : s === 'companies' ? t('Companies') : s === 'paper' ? t('Paper') : t('Concepts') }))} />
      )}
      {on('courses') && <Courses p={p} />}
      {on('phases') && <Phases p={p} />}
      {on('companies') && <Companies p={p} />}
      {/* kept mounted while another section shows on a phone: a running clock must survive a tap on the Seg */}
      {has.includes('paper') && <div hidden={!on('paper')}><MockTimer p={p} /></div>}
      {on('concepts') && <Concepts h={h} p={p} today={today} />}
      {on('concepts') && <WeekTile days={p.week} today={today} title={t('This week on this path')} />}
    </div>
  );
}
