import { Copy } from 'lucide-react';
import { useRef, type ReactNode } from 'react';
import Num from '../Num';
import { Board, Row, State } from '../../Board';
import Button from '../../Button';
import { copyText } from '../copy';
import { useStore } from '../../store';
import { brainBus } from '../brainBus';
import { FirstRun } from '../home/Home';
import { SettleRow, drafts } from '../home/Exams';
import { CtxProvider, useCtx, useHome } from '../home/ctx';
import { GROUPS, STATE_SHAPE, STATE_WORD, fmtDay, plural } from '../home/model';
import { DashRow, Empty, PageLink, StateWord } from '../home/ui';
import { readerBus } from '../reader/bus';
import Weeks, { type Week } from './Weeks';

/* eslint-disable @typescript-eslint/no-explicit-any */
// The Study tab (R25; students only). It calls no API of its own; the settle buttons are Home's (live only).
const STATES = ['solid', 'learning', 'needs_refresh', 'unverified', 'not_started'] as const;
const OUTCOME: Record<string, [string, string]> = {
  pass: ['✓', 'Passed'], fail: ['✗', 'Failed'], pending: ['…', 'Pending'], taken: ['◷', 'Waiting for the result'], unknown: ['?', 'Unknown'],
};
const Bit = ({ children }: { children: ReactNode }) => <span className="sub-bit tabular">{children}</span>;

function Sprint({ plans }: { plans: any[] }) {
  if (!plans.length) return null;
  return (
    <section className="board" id="b-sprint" aria-label="Plans">
      {plans.map((p) => (
        <Row key={p.id ?? p.title} title={<PageLink id={p.id}>{p.title}</PageLink>}
          sub={<><Bit>{p.next?.length ? `Next: ${p.next[0]}` : 'All steps done'}</Bit><Bit>{`${p.done} done, ${p.left} left`}</Bit></>} />
      ))}
    </section>
  );
}

function Tiles({ counts }: { counts: Record<string, number> }) {
  return (
    <div className="st-tiles" role="group" aria-label="Concepts by state">
      {STATES.map((s) => (
        <button key={s} type="button" className="st-tile" data-state={s} onClick={() => brainBus.showState(s)}>
          <State s={STATE_SHAPE[s]} word={STATE_WORD[s]} />
          <Num className="st-n tabular" value={counts[s] || 0} />
          <span className="visually-hidden">concepts, show on the 2D map</span>
        </button>
      ))}
    </div>
  );
}

function Plan() {
  const { home, openable } = useCtx();
  const leeches = (home.leeches || []) as any[], leech = new Set(leeches.map((x) => x.id));
  const today = (home.today || []) as any[];
  const first = leeches[0]?.id as string | undefined;
  const text = leeches.length === 1 ? '1 concept keeps slipping: simplify its note.' : `${leeches.length} concepts keep slipping: simplify their notes.`;
  return (
    <div id="st-plan">
      {leeches.length > 0 && (
        <p className="st-leech">{first && openable(first) ? <button type="button" className="linkbtn" onClick={(e) => readerBus.open(first, e.currentTarget)}>{text}</button> : text}</p>
      )}
      {home.first_run ? <FirstRun id="st-first-run" /> : home.plan_cleared ? (
        <div className="board done-card">Done for today <span aria-hidden="true">✓</span></div>
      ) : !today.length && <Empty>Nothing planned yet. Run /keepfold in Claude to pick what to learn next.</Empty>}
      {Object.entries(GROUPS).map(([kind, head]) => {
        const items = today.filter((i) => i.kind === kind);
        return items.length ? (
          <section key={kind} className="board">
            <div className="board-band"><h3>{head}</h3></div>
            {items.map((i) => (
              <DashRow key={i.id} id={i.id} title={i.title} left={<StateWord state={i.state} />} sub={i.why === head ? '' : i.why}
                right={leech.has(i.id) ? <span className="kind" title={i.why}>Keeps slipping</span> : undefined} />
            ))}
          </section>
        ) : null;
      })}
    </div>
  );
}

// the weighted Solid share, named as such, beside the plain topic count
function readiness(r: any) {
  const topics = `${r.solid} of ${plural(r.total, 'topic')}`;
  if (r.share == null) return { pct: Math.round((100 * r.solid) / r.total), label: `${topics} solid` };
  const pct = Math.round(100 * r.share);
  return { pct, label: `${pct}% of the test's weight solid, ${topics}` };
}

function Assess({ a }: { a: any }) {
  const r = a.readiness || {}, n = a.days_left;
  const when = n == null ? 'Date not set' : n === 0 ? 'Today' : n === 1 ? 'Tomorrow' : `In ${n} days`;
  const name = a.company || a.id, said = a.kind && !String(name).toLowerCase().includes(String(a.kind).toLowerCase());
  let meter: ReactNode;
  if (r.total) {
    const { pct, label } = readiness(r);
    const day = a.date ? new Date(a.date + 'T12:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) : '';
    meter = (
      <>
        <div className="meter-row">
          <span className="meter" role="img" aria-label={label}><span className="meter-f" style={{ width: `${pct}%` }} /></span>
          <span className="meter-v tabular">{`Ready ${pct}%`}</span>
        </div>
        <div className="brow-sub">{label}</div>
        {r.forecast != null ? <div className="brow-sub">{`Forecast recall on ${day}: ${Math.round(100 * r.forecast)}%`}</div>
          : r.calibrating ? <div className="brow-sub">{r.calibrating.n < r.calibrating.need ? `Forecast after ${r.calibrating.need} checked reviews (${r.calibrating.n} so far)` : 'Forecast still calibrating: not yet better than a guess'}</div> : null}
      </>
    );
  } else meter = <div className="brow-sub">No tested topics recorded</div>;
  return (
    <section className="board st-assess">
      <div className="brow">
        <div className="brow-t">
          <h3 className="st-h3"><PageLink id={a.id}>{[name, said ? a.kind : ''].filter(Boolean).join(', ')}</PageLink></h3>
          <span className="brow-sub">{`${when}${a.date ? ', ' + fmtDay(a.date) : ''}`}</span>
        </div>
      </div>
      <div className="st-body">
        {meter}
        {(a.domains || []).length > 0 && <div className="chip-list">{a.domains.map((d: string) => <span key={d} className="chip-region">{d}</span>)}</div>}
        <div className="st-acts"><Button onClick={() => copyText(`/keepfold mock ${a.id}`)}><Copy size={16} strokeWidth={1.75} aria-hidden="true" />Copy mock prompt</Button></div>
      </div>
    </section>
  );
}
function Coming() {
  const { home } = useCtx();
  const U = (home.unsettled || []) as any[], A = (home.assessments || []) as any[], apps = (home.applications || []) as any[], errs = (home.oa_errors || []) as any[];
  const settling = useStore(drafts).settling;
  return (
    <div id="st-coming">
      {U.length > 0 ? (
        <section className="board">
          {U.map((u) => <SettleRow key={u.id} scope="st:" u={u} openKey={settling} setOpen={(k) => drafts.set({ settling: k })} />)}
        </section>
      ) : !A.length && <Empty>Nothing scheduled. Tell any Claude chat about a test and its date.</Empty>}
      {A.map((a) => <Assess key={a.id} a={a} />)}
      {apps.length > 0 && (
        <Board id="b-apps" title="Applications">
          {apps.map((p) => {
            const e = p.eligibility;
            const ok = e && (e.verdict === 'eligible' ? 'Eligible' : `${e.verdict === 'unknown' ? 'Eligibility unknown' : e.verdict}: ${e.why}`);
            return <DashRow key={p.id} id={p.id} title={p.title} sub={<>{[p.stage_word, ok, p.why].filter(Boolean).map((b: string, i: number) => <Bit key={i}>{b}</Bit>)}</>} />;
          })}
        </Board>
      )}
      {errs.length > 0 && <p className="brow-sub st-errs">{'Where test marks went: ' + errs.map((x) => `${x.label} (${x.n})`).join(', ')}</p>}
    </div>
  );
}

function Mistakes() {
  const open = ((useCtx().home.mistakes || []) as any[]).filter((m) => m.status === 'open').slice(0, 5);
  const had = useRef(false);
  if (open.length) had.current = true;
  return (
    <div>
      {!open.length && <Empty mood="sleep">{had.current ? 'All mistakes fixed. None open now.' : 'No open mistakes. A wrong answer in a graded check shows up here until it is fixed.'}</Empty>}
      {open.length > 0 && (
        <section className="board">
          {open.map((m) => (
            <div className="brow" key={m.id}>
              <div className="brow-t">
                <div className="brow-line"><span aria-hidden="true">⚑</span><PageLink id={m.id}>{m.title}</PageLink><span className="tabular brow-sub">{`${m.count} open`}</span></div>
                {m.last_day && <span className="brow-sub">{'Last ' + fmtDay(m.last_day)}</span>}
              </div>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

function Body() {
  const { home } = useCtx();
  const hist = home.history || { weeks: [], assessments: [], mistakes: {} };
  const rows = (hist.assessments || []) as any[], conf = (home.confidence || []) as any[];
  return (
    <div className="study">
      <Sprint plans={(home.plans || []) as any[]} />
      <Tiles counts={home.counts || {}} />
      <div className="st-cols">
        <div>
          <h2 className="st-h">Today's plan</h2>
          <Plan />
        </div>
        <div>
          <h2 className="st-h">Coming up</h2>
          <Coming />
          <h2 className="st-h">Open mistakes</h2>
          <Mistakes />
        </div>
      </div>
      <h2 className="st-h">Answers per week (graded, last 8 weeks)</h2>
      <div className="board st-pad"><Weeks weeks={(hist.weeks || []) as Week[]} /></div>
      <h2 className="st-h">Assessments</h2>
      <div className="board" id="b-hist">
        {!rows.length && <Empty>No assessments yet. Tell any Claude chat about a test and its date.</Empty>}
        {rows.map((a) => {
          const [glyph, word] = OUTCOME[a.outcome] || ['?', String(a.outcome)];
          return (
            <div className="brow" key={a.id}>
              <div className="brow-t">
                <div className="brow-line"><span className="brow-ttl">{[a.company || a.id, a.kind].filter(Boolean).join(', ')}</span></div>
                <span className="brow-sub tabular">{a.date ? fmtDay(a.date) + ' ' + a.date.slice(0, 4) : 'Date not set'}</span>
              </div>
              <div className="brow-acts"><span className="state"><span aria-hidden="true">{glyph}</span>{word}</span>{a.score && <span className="brow-sub tabular">{'Score ' + a.score}</span>}</div>
            </div>
          );
        })}
      </div>
      <h2 className="st-h">Mistakes, last 30 days</h2>
      <div className="st-stats">
        <div className="board st-stat"><span className="st-n tabular">{hist.mistakes?.opened ?? 0}</span><span>Opened</span></div>
        <div className="board st-stat"><span className="st-n tabular">{hist.mistakes?.resolved ?? 0}</span><span>Resolved</span></div>
      </div>
      <h2 className="st-h">How sure vs how often right</h2>
      <div className="board st-pad">
        {!conf.some((r) => r.n) ? <p className="st-p">No answers with a "how sure" (1-4) yet. Say how sure you are when you answer in /keepfold review.</p> : (
          <>
            <p className="st-p brow-sub">Each time you answer, you say how sure you are. This is how often you were right at each level, over all your answers.</p>
            {conf.map((r, i) => (
              <p key={i} className="st-p tabular">{r.share == null ? `When you said ${r.label}: not enough answers yet (${r.n})` : `When you said ${r.label}, you were right ${r.right} of ${r.n} times`}</p>
            ))}
          </>
        )}
      </div>
    </div>
  );
}

export default function Study() {
  const home = useHome();
  return home ? <CtxProvider home={home}><Body /></CtxProvider> : null;
}
