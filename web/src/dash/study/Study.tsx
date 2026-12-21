import { useState, type ReactNode } from 'react';
import { Copy } from 'lucide-react';
import { Bars, Btn, Chip, Ring, Tile } from '../../kit';
import { fmt, t, tn } from '../../i18n';
import PageHead from '../../shell/PageHead';
import Dock from '../../shell/Dock';
import { copyText } from '../copy';
import { PrivateToggle } from '../Notices';
import { readerBus } from '../reader/bus';
import type { Home } from '../store';
import Gauge from './Gauge';
import { LAYOUT, SCENARIOS, appTitle, explainItems, gaugeOf, openMistakes, subjectsOf, testOf, topicsOf, weekBars, type Assessment, type Scenario, type Tile as TileKey } from './model';
import { useScenario } from './scenario';
import Subjects from './Subjects';
import './study.css';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The Study page (students only). Scenario chips choose what comes first; every number is a fold of the dashboard data.
// It calls no API of its own: its actions copy a prompt for Claude (the learner's chat), or keep a thought through the dock.

const NAME: Record<Scenario, () => string> = { exam: () => t('Exam'), interview: () => t('Interview'), explain: () => t('Explain it back') };
const WHY = {
  'no-exam': () => t('No test with a date yet. Tell any Claude chat about a test and its date.'),
  'no-interview': () => t('No interview or application yet. Tell any Claude chat about one.'),
  'no-explain': () => t('Nothing taught is waiting to be checked.'),
};
const WHY_ID = 'st4-why';
const nameOf = (a: Assessment) => String(a.company || a.id);
const when = (a: Assessment) => (a.days_left === 0 ? t('Today') : a.days_left === 1 ? t('Tomorrow') : tn(a.days_left, 'In {n} day', 'In {n} days'));
const day = (iso: string, o: Intl.DateTimeFormatOptions) => fmt.date(iso.slice(0, 10) + 'T12:00', o);
const today = (h: Home) => h.day || String(h.as_of ?? '').slice(0, 10);

function headText(h: Home, s: Scenario | null): { title: string; lead: ReactNode } {
  const a = testOf(h, s);
  if (a) return { title: nameOf(a), lead: <><b>{when(a)}</b>{a.date ? `, ${day(a.date, { day: 'numeric', month: 'short' })}` : ''}</> };
  if (s === 'explain') return { title: t('Explain it back'), lead: tn(explainItems(h).length, '{n} concept taught and not checked yet', '{n} concepts taught and not checked yet') };
  if (s === 'interview') return { title: t('Placement prep'), lead: tn(((h.applications || []) as any[]).length, '{n} application open', '{n} applications open') };
  const g = gaugeOf(h, undefined);
  return { title: t('Study'), lead: g ? tn(g.solid, '{n} concept is solid so far', '{n} concepts are solid so far') : t('Nothing to study yet. Run /keepfold in Claude to pick what to learn next.') };
}

/** The page head: the title of what the chip chose, its one line, and the chips. */
export function StudyHead() {
  const { home, av, scenario, pick } = useScenario();
  // the scenario whose chip is switched off and was pressed: its reason shows as one line under the chips
  const [why, setWhy] = useState<Scenario | null>(null);
  if (!home || !av) return null;
  const { title, lead } = headText(home, scenario);
  return (
    <PageHead
      id="h-study" display title={title} lead={lead} date
      lock={<PrivateToggle />}
      aside={(
        <div className="st4-chips">
          <div className="st4-chiprow" role="group" aria-labelledby="st4-for"><span id="st4-for" className="t-label st4-for">{t('Studying for:')}</span>
            {SCENARIOS.map((s) => (
              <Chip
                key={s} selected={scenario === s} aria-disabled={!av[s].on || undefined} aria-describedby={!av[s].on && why === s ? WHY_ID : undefined}
                onClick={() => (av[s].on ? (setWhy(null), pick(s)) : setWhy(s))}
              >
                {NAME[s]()}
              </Chip>
            ))}
          </div>
          <p id={WHY_ID} className="st4-why" role="status">{why && av[why].why ? WHY[av[why].why!]() : ''}</p>
        </div>
      )}
    />
  );
}

const Label = ({ children, right }: { children: ReactNode; right?: ReactNode }) => (
  <div className="st4-lab"><h2 className="t-label">{children}</h2>{right && <span className="t-data t-soft st4-right">{right}</span>}</div>
);

function GaugeTile({ h, s }: { h: Home; s: Scenario | null }) {
  const a = testOf(h, s);
  const g = gaugeOf(h, a);
  if (!g) return <Tile as="section" className="st4-tile st4-empty" data-k="gauge"><Label>{t('Readiness')}</Label><p className="t-soft">{t('Nothing to study yet. Run /keepfold in Claude to pick what to learn next.')}</p></Tile>;
  const r = a?.readiness;
  const overview = g.basis === 'overview';
    const head = overview ? t('{solid} / {total} solid', { solid: g.solid, total: g.total }) : r.forecast != null ? t('Forecast recall on the day: {pct}%', { pct: Math.round(100 * r.forecast) }) : t('{solid} / {total} solid', { solid: g.solid, total: g.total });
  return (
    <Tile as="section" className="st4-tile st4-gauge" data-k="gauge" aria-label={t('Readiness')}>
      <Gauge big={overview ? `${g.solid} / ${g.total}` : `${g.pct}%`} lit={g.lit} label={overview ? t('{solid} of {total} solid', { solid: g.solid, total: g.total }) : t('{pct}% ready', { pct: g.pct })} word={overview ? t('solid') : t('ready')} />
      <div className="st4-trend">
        <h2 className="t-title st4-head">{head}</h2>
        {g.delta != null && (
          <p className="t-soft">
            {g.delta === 0 ? t('Same as a week ago ({pct}%).', { pct: g.before }) : t('Up from {pct}% a week ago.', { pct: g.before })}
            {g.delta > 0 && <> <b className="st4-up t-data">+{g.delta}</b></>}
          </p>
        )}
        {s === 'interview'
          ? (
            <Btn variant="primary" className="st4-go st4-start" onClick={() => void copyText(a ? `/keepfold mock ${a.id}` : '/keepfold mock')} data-sound="keep">
              <span className="st4-start-l"><Copy size={16} aria-hidden="true" />{t('Copy mock prompt')}</span>
              <span className="st4-start-s">{t('/keepfold mock · paste in Claude')}</span>
            </Btn>
          )
          : (
            <Btn variant="primary" className="st4-go st4-start" onClick={() => void copyText('/keepfold review')} data-sound="keep">
              <span className="st4-start-l"><Copy size={16} aria-hidden="true" />{t('Copy review prompt')}</span>
              <span className="st4-start-s">{t('/keepfold review · paste in Claude')}</span>
            </Btn>
          )}
      </div>
    </Tile>
  );
}

function TopicsTile({ h, s }: { h: Home; s: Scenario | null }) {
  const a = testOf(h, s);
  const rows = topicsOf(h, a), now = today(h);
  const due = (d: string | null) => (!d ? '' : d.slice(0, 10) <= now ? t('Due today') : t('Due {day}', { day: day(d, { day: 'numeric', month: 'short' }) }));
  return (
    <Tile as="section" className="st4-tile st4-topics" data-k="topics">
      <Label>{a ? t('Topics for {test}', { test: nameOf(a) }) : t('Topics')}</Label>
      {!rows.length && <p className="t-soft st4-none">{t('No topics yet.')}</p>}
      <ul className="st4-rows">
        {rows.map((r) => (
          <li key={r.id} className="st4-trow">
            <Ring value={r.pct} hot={r.hot} />
            <span className="st4-name"><span data-user-content>{r.title}</span>{r.hot && <span className="st4-needs">{t('Needs you most')}</span>}</span>
            <span className="st4-when t-data t-soft">{due(r.due)}</span>
            <span className="st4-pct t-data">{r.pct}%</span>
          </li>
        ))}
      </ul>
    </Tile>
  );
}

function WeekTile({ h }: { h: Home }) {
  const bars = weekBars(h.history?.days, today(h));
  if (!bars) return null;
  if (!bars.total) return <Tile as="section" className="st4-tile st4-week" data-k="week"><Label>{t('This week')}</Label><p className="t-soft st4-none">{t('No answers yet this week. Start a review to put the first bar up.')}</p></Tile>;
  const labels = (h.history.days as { day: string }[]).map((d) => day(d.day, { weekday: 'short' }));
  return (
    <Tile as="section" className="st4-tile st4-week" data-k="week">
      <Label right={tn(bars.total, '{n} answer', '{n} answers')}>{t('This week')}</Label>
      <Bars values={bars.values} lit={bars.lit} labels={labels} label={t('Graded answers each day this week: {list}', { list: labels.map((l, i) => `${l} ${(h.history.days as any[])[i].answers}`).join(', ') })} />
    </Tile>
  );
}

const missed = (n: number) => (n === 1 ? t('missed once') : n === 2 ? t('missed twice') : t('missed {n} times', { n }));
function MistakesTile({ h }: { h: Home }) {
  const rows = openMistakes(h), known = new Set(h.pages.map((p) => p.id));
  return (
    <Tile as="section" className="st4-tile st4-miss" data-k="mistakes">
      <Label>{t('Mistakes to retry')}</Label>
      {!rows.length && <p className="t-soft st4-none">{t('No open mistakes right now.')}</p>}
      <ul className="st4-mlist">
        {rows.map((m) => (
          <li key={m.id}>
            <span className="st4-mname">
              {known.has(m.id)
                ? <button type="button" className="st4-link" data-user-content onClick={(e) => readerBus.open(m.id, e.currentTarget)}>{m.title}</button>
                : <span data-user-content>{m.title}</span>}
              <em>{missed(m.count)}</em>
            </span>
            <Btn variant="secondary" sm onClick={() => void copyText(`/keepfold learn ${m.id}`)} aria-label={t('Retry: {title}', { title: m.title })}>{t('Retry')}</Btn>
          </li>
        ))}
      </ul>
    </Tile>
  );
}

const KIND: Record<string, () => string> = { unchecked: () => t('Taught, not yet checked'), asked: () => t('Asked, not graded') };
function ExplainTile({ h }: { h: Home }) {
  const rows = explainItems(h).slice(0, 6);
  return (
    <Tile as="section" className="st4-tile st4-explain" data-k="explain">
      <Label>{t('To explain back')}</Label>
      <ul className="st4-mlist">
        {rows.map((i) => (
          <li key={i.id}>
            <span className="st4-mname"><span data-user-content>{i.title}</span><em>{(KIND[i.kind] ?? (() => ''))()}</em></span>
            <Btn variant="ghost" sm onClick={() => void copyText(`/keepfold learn ${i.id}`)} aria-label={t('Explain back: {title}', { title: i.title })}>{t('Explain')}</Btn>
          </li>
        ))}
      </ul>
      <Btn variant="primary" className="st4-go" onClick={() => void copyText('/keepfold learn')} data-sound="keep">{t('Start explaining')}</Btn>
    </Tile>
  );
}

const APPS_SHOWN = 6;
const stageOf = (p: any) => (p.stage === 'interview' || p.stage === 'oa' ? p.stage : 'applied');
function AppsTile({ h }: { h: Home }) {
  const all = (h.applications || []) as any[];
  const [more, setMore] = useState(false);
  const rows = more ? all : all.slice(0, APPS_SHOWN);
  return (
    <Tile as="section" className="st4-tile st4-apps" data-k="apps">
      <Label>{t('Applications')}</Label>
      {!rows.length && <p className="t-soft st4-none">{t('No applications yet.')}</p>}
      <ul className="st4-mlist st4-alist">
        {rows.map((p) => (
          <li key={p.id}><span className="st4-mname" data-user-content>{appTitle(p.title, p.id)}</span><em className="st4-pill" data-stage={stageOf(p)} data-user-content>{p.stage_word}</em></li>
        ))}
      </ul>
      {all.length > APPS_SHOWN && <Btn variant="ghost" sm className="st4-all" aria-expanded={more} onClick={() => setMore(!more)}>{more ? t('Show fewer') : t('View all {n}', { n: all.length })}</Btn>}
    </Tile>
  );
}

function tile(k: TileKey, h: Home, s: Scenario | null) {
  switch (k) {
    case 'gauge': return <GaugeTile key={k} h={h} s={s} />;
    case 'topics': return <TopicsTile key={k} h={h} s={s} />;
    case 'week': return <WeekTile key={k} h={h} />;
    case 'mistakes': return <MistakesTile key={k} h={h} />;
    case 'explain': return <ExplainTile key={k} h={h} />;
    case 'apps': return <AppsTile key={k} h={h} />;
  }
}

/** The body: the scenario's first tile is the hero, the tall tile (topics or applications) stands beside it, the rest sit in a pair under it. */
export default function Study() {
  const { home, scenario } = useScenario();
  if (!home) return null;
  const order = LAYOUT[scenario ?? 'exam'], [hero, ...rest] = order, subjects = subjectsOf(home);
  const tall = rest.find((k) => k === 'topics' || k === 'apps'), pair = rest.filter((k) => k !== tall);
  return (
    <>
      <Subjects rows={subjects} today={today(home)} />
      <div className="st4" data-scenario={scenario || undefined}>
        {tile(hero, home, scenario)}
        {tall && tile(tall, home, scenario)}
        <div className="st4-pair">{pair.map((k) => tile(k, home, scenario))}</div>
      </div>
    </>
  );
}

/** The dock: Enter copies the question as a prompt for Claude (the study happens in the learner's chat); Ctrl Enter keeps the thought. */
export function StudyDock({ onKeep }: { onKeep: (text: string) => Promise<void> }) {
  return (
    <Dock
      placeholder={t('Ask for a quiz, or explain a topic back')} hint={t('Enter asks · Ctrl Enter keeps')} onKeep={onKeep}
      onAsk={(typed) => {
        const text = typed.startsWith('/') ? typed : '/keepfold ' + typed; // the person's own words, after the command that starts the skill
        return copyText(text);
      }}
    />
  );
}
