import { useEffect, useRef, useState } from 'react';
import { Panel, Empty, Button, Choices, Details } from '../settings/ui';
import { Input, Row as SettingsRow } from '../kit';
import { post, setEdition } from '../actions';
import { confirmDialog, toast } from '../feedback';
import { fmt, t, tn } from '../i18n';
import { peekSection, putSection } from '../lifecycle';
import { HowIWork, type How } from './how';
import { ThenAndNow } from './then';
import { EDITIONS } from '../state';
import '../about.css';

/* R9 About you (INVENTORY R9, S-5). Goal text, playbook titles and summaries (and, in how.tsx, task words and tool names) are untrusted: they are set as text, never as markup.
   The edition and the picks apply at once. A save's answer may
   carry picks, goals and edition: it replaces the cached section answer (putSection), so nothing asks the app a second time. */
type Goal = { id: string; text: string };
type Playbook = { id: string; title: string; summary: string; ticked?: boolean };
// the starter playbooks' title and one line, per template id (assets/playbooks/*.md, in English): the list is drawn in the user's language; the copied page stays the English template
const PLAYBOOK: Record<string, [string, string]> = {
  'adopt-a-skill': [t('Adopt a skill'), t('Add an AI skill from someone else only after I have read it and checked what it can do.')],
  'analyse-data': [t('Analyse data'), t('Answer a question from data, and check the answer before I trust it.')],
  'build-an-app': [t('Build an app'), t('Build an app in small steps that always run, from a plan to shipping.')],
  'debug-with-me': [t('Debug with me'), t('Find the cause of a bug step by step instead of guessing at fixes.')],
  'design-an-app': [t('Design an app'), t('Shape an app or a screen from a clear brief to a design I can build.')],
  'explain-at-my-level': [t('Explain at my level'), t('Explain a topic so I really follow it, starting from what I already know.')],
  'hand-off-to-another-ai': [t('Hand off to another AI'), t('Pass a task to another AI app so it can pick up where I stopped, without me re-explaining it.')],
  'interview-prep': [t('Interview prep'), t('Get me ready for a job or internship interview with practice, not a lecture.')],
  'make-slides': [t('Make slides'), t('Turn what I know into a short deck that one audience can follow.')],
  'review-code-my-way': [t('Review code my way'), t('Review my code the way I like it reviewed, in a fixed order.')],
  'study-session': [t('Study session'), t('Run a focused study session on one topic, with quizzing instead of rereading.')],
  'weekly-review': [t('Weekly review'), t('Look back at my week and set up the next one in about fifteen minutes.')],
  'write-in-my-voice': [t('Write in my voice'), t('Draft emails, posts and notes so they sound like me, not like a template.')],
};
type StarterPage = { id: string; kind: string; title: string; summary: string; outline: string[] };
type Starter = { id: string; title: string; summary: string; added: boolean; pages: StarterPage[] };
type Gap = { area: string; live: number; last: string | null };
type Mood = { day: string; mood: number | null; energy: number | null };
type Data = { picks: string[]; edition: string; goals: Goal[]; max_chars: number; playbooks: Playbook[]; how?: How[]; starters?: Starter[]; gaps?: Gap[]; mood?: Mood[]; today?: string };
// the gap map's areas (gaps.py AREAS): the label per area id, in the user's language
const AREA: Record<string, string> = {
  study_work: t('Study and work'), goals: t('Goals'), learning: t('How you learn'), communication: t('How you like answers'), coding: t('Coding and tools'),
  career: t('Career'), personal: t('Personal'), strengths: t('Strengths and values'), setup: t('Your computer and software'),
};
// the starter packs' title and one line, per pack id (assets/starters/*/pack.md, in English); the pages a pack adds keep their English names
const STARTER: Record<string, [string, string]> = {
  'college-semester': [t('College semester'), t('Set up a semester: subjects, deadlines, a weekly rhythm and exam preparation.')],
  'entrance-exam-plan': [t('JEE/NEET-style study plan'), t('A weekly rhythm for a long entrance exam, plus an error log for your mistakes.')],
  'placement-prep': [t('Placement prep'), t('A plan for campus placements, and a checklist for your resume.')],
};

// PLAN 13.1 screen 1: the six picks (app.js WG_PICKS)
const WG_PICKS: [string, string][] = [['student', t('I’m a student')], ['learning', t('Learning something new')], ['working', t('Working on something')],
  ['research', t('Researching')], ['goals', t('I have goals to reach')], ['remember', t('I want my AI apps to remember me')]];

async function aboutDo(path: string, body: unknown, said?: string): Promise<boolean> {
  const r = await post<Partial<Data>>(path, body);
  if (!r) return false;
  const old = peekSection('about') as Data;
  putSection('about', { ...old, ...(r.picks && { picks: r.picks }), ...(r.goals && { goals: r.goals }), ...(r.edition && { edition: r.edition }), ...(r.how && { how: r.how }), ...(r.starters && { starters: r.starters }) });
  if (r.edition) setEdition(r.edition);
  if (said) toast.ok(said);
  return true;
}

// A pick applies the moment it is made (no Save button); a refused save puts the old choice back.
function Edition({ d }: { d: Data }) {
  const [ed, setEd] = useState(d.edition);
  const pick = async (v: string) => {
    const old = ed;
    setEd(v);
    if (!(await aboutDo('/api/about/edition', { edition: v }, t('Saved. Home changes the next time you open it.')))) setEd(old);
  };
  return (
    <Panel title={t('What you use Keepfold for')} id="about-edition">
      <p className="abt-help">{t('This changes Home, the screens and the tools your AI apps are offered. Your notes and history stay exactly as they are, and switching back brings everything back.')}</p>
      <div className="abt-chips">
        <Choices kind="one" cards label={t('What will you use Keepfold for?')} value={ed} onChange={(v) => void pick(v)}
          options={EDITIONS.map(([id, label]) => ({ value: id, label, id: 'about-ed-' + id }))} />
      </div>
      <p className="abt-help" id="about-ed-what">{EDITIONS.find((x) => x[0] === ed)?.[2]}</p>
      <Details id="about-picks" label={t('What brings you here')}><Picks d={d} /></Details>
    </Panel>
  );
}

function Picks({ d }: { d: Data }) {
  const [picks, setPicks] = useState(d.picks);
  const toggle = async (id: string, on: boolean) => {
    const old = picks, next = on ? [...picks, id] : picks.filter((p) => p !== id);
    setPicks(next);
    if (!(await aboutDo('/api/about/picks', { picks: next }, t('Saved.')))) setPicks(old);
  };
  return (
    <>
      <p className="abt-help">{t('Your picks only choose the order of Home. AI apps never see them.')}</p>
      <div className="abt-chips">
        <Choices kind="many" label={t('What brings you to Keepfold?')} value={picks} onToggle={(id, on) => void toggle(id, on)}
          options={WG_PICKS.map(([id, label]) => ({ value: id, label, id: 'about-pick-' + id }))} />
      </div>
    </>
  );
}

function GoalEdit({ g, max, done }: { g: Goal; max: number; done: () => void }) {
  const [text, setText] = useState(g.text);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), []);
  return (
    <SettingsRow
      label={<Input ref={ref} id="about-goal-edit" className="st-in abt-in" type="text" value={text} maxLength={max} spellCheck aria-label={t('Reword this goal')}
        onChange={(e) => setText(e.target.value)} />}
      actions={(
        <>
          <Button variant="primary" onClick={async () => { if (await aboutDo('/api/about/goal', { op: 'revise', id: g.id, text }, t('Saved.'))) done(); }}>{t('Save')}</Button>
          <Button variant="quiet" onClick={done}>{t('Cancel')}</Button>
        </>
      )} />
  );
}

let hadGoals = false; // a list that was filled and is empty now says so quietly
function Goals({ d }: { d: Data }) {
  if (d.goals.length) hadGoals = true;
  const [edit, setEdit] = useState<string | null>(null);
  const [text, setText] = useState('');
  const back = useRef<string | null>(null); // the goal whose Edit button takes focus back after Save or Cancel
  const btns = useRef(new Map<string, HTMLButtonElement | null>());
  useEffect(() => {
    if (edit === null && back.current) btns.current.get(back.current)?.focus();
    back.current = null;
  }, [edit]);
  const add = async () => {
    if (await aboutDo('/api/about/goal', { op: 'add', text }, t('Goal added.'))) setText('');
  };
  return (
    <Panel title={t('Your goals')} id="about-goals">
      {d.goals.map((g) => (edit === g.id
        ? <GoalEdit key={g.id} g={g} max={d.max_chars} done={() => { back.current = g.id; setEdit(null); }} />
        : (
          <SettingsRow key={g.id} label={<span className="abt-goal">{g.text}</span>}
            actions={(
              <>
                <button ref={(e) => { btns.current.set(g.id, e); }} type="button" className="k-btn" data-sm data-variant="ghost" onClick={() => setEdit(g.id)}>{t('Edit')}</button>
                <Button variant="quiet" onClick={() => aboutDo('/api/about/goal', { op: 'retire', id: g.id }, t('Goal retired.'))}>{t('Retire')}</Button>
              </>
            )} />
        )))}
      {!d.goals.length && <Empty kind={hadGoals ? 'cleared' : 'first'}>{hadGoals ? t('All goals retired. Add the next one below.') : t('No goals yet. Add your first one below.')}</Empty>}
      <SettingsRow
        label={(
          <span className="abt-new">
            <label htmlFor="about-goal-new">{t('New goal')}</label>
            <Input id="about-goal-new" className="st-in abt-in" type="text" value={text} maxLength={d.max_chars} spellCheck placeholder={t('Clear the GATE exam by Feb 2027')}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); void add(); } }} />
          </span>
        )}
        actions={<Button variant={text.trim() ? 'primary' : 'secondary'} onClick={add}>{t('Add goal')}</Button>} />
    </Panel>
  );
}

function Playbooks({ d }: { d: Data }) {
  const first = () => new Set(d.playbooks.filter((p) => p.ticked).map((p) => p.id));
  const [ticks, setTicks] = useState(first);
  const [copied, setCopied] = useState(first); // the ticks as last copied (or shown)
  const dirty = ticks.size !== copied.size || [...ticks].some((id) => !copied.has(id));
  const copy = async () => {
    let n = 0;
    for (const p of d.playbooks) if (ticks.has(p.id) && await post('/api/playbooks/copy', { id: p.id })) n++;
    if (n) {
      toast.ok(tn(n, 'Copied {n} playbook.', 'Copied {n} playbooks.'));
      setCopied(new Set(ticks));
    }
  };
  return (
    <Panel title={t('Starter playbooks')} id="about-playbooks" action={<Button className="abt-save" variant={dirty ? 'primary' : 'secondary'} onClick={copy}>{t('Copy ticked playbooks')}</Button>}>
      <p className="abt-help">{t('A copy is your own page. Change it however you like.')}</p>
      {d.playbooks.map((p) => (
        <SettingsRow key={p.id} label={<b data-user-content>{PLAYBOOK[p.id]?.[0] ?? p.title}</b>} detail={<span data-user-content>{PLAYBOOK[p.id]?.[1] ?? p.summary}</span>}
          check={{ id: 'about-pb-' + p.id, checked: ticks.has(p.id), quiet: true,
            onChange: (on) => setTicks((o) => { const n = new Set(o); if (on) n.add(p.id); else n.delete(p.id); return n; }) }} />
      ))}
    </Panel>
  );
}

// Starter packs: a preview of each page first (nothing is written), then Add; Remove deletes the pages you have not changed.
function StarterPacks({ rows }: { rows: Starter[] }) {
  const add = (p: Starter) => aboutDo('/api/starters/add', { id: p.id }, t('Added “{title}”. Find it in your notes.', { title: STARTER[p.id]?.[0] ?? p.title }));
  const remove = (p: Starter) => confirmDialog({
    title: t('Remove “{title}”?', { title: STARTER[p.id]?.[0] ?? p.title }), ok: t('Remove'), cancelFirst: true,
    body: <p>{t('Pages you have not changed are deleted. A page you changed or ticked stays.')}</p>,
    run: () => { void aboutDo('/api/starters/remove', { id: p.id }, t('Removed the pages you had not changed.')); },
  });
  return (
    <Panel title={t('Starter packs')} id="about-starters">
      <p className="abt-help">{t('A few pages and a study plan to start from. Look first; nothing is added until you press Add.')}</p>
      {rows.map((p) => (
        <SettingsRow key={p.id} label={<b>{STARTER[p.id]?.[0] ?? p.title}</b>}
          detail={(
            <>
              <span>{STARTER[p.id]?.[1] ?? p.summary}</span>
              <Details id={'about-st-' + p.id} label={t('What it adds')}>
                <ul className="abt-pack">{p.pages.map((pg) => (
                  <li key={pg.id}><b data-user-content>{pg.title}</b>{pg.outline.length > 0 && <span data-user-content>{': ' + pg.outline.join(', ')}</span>}</li>
                ))}</ul>
              </Details>
            </>
          )}
          actions={p.added ? <Button variant="quiet" onClick={() => remove(p)}>{t('Remove')}</Button> : <Button variant="secondary" onClick={() => add(p)}>{t('Add')}</Button>} />
      ))}
    </Panel>
  );
}

// What Keepfold knows, per area: the live lines it holds and the day the newest was written, thinnest first (a fold of your pages, nothing stored). Counts and days, never a line.
function Gaps({ rows }: { rows: Gap[] }) {
  return (
    <Panel title={t('What Keepfold knows about you')} id="about-gaps">
      <p className="abt-help">{t('Lines held per area, the thinnest first. Only counts and days are shown.')}</p>
      {rows.map((g) => (
        <SettingsRow key={g.area} label={AREA[g.area] ?? g.area}
          detail={g.live ? [tn(g.live, '{n} line', '{n} lines'), g.last ? t('Last updated {day}', { day: fmt.date(g.last + 'T12:00', { day: 'numeric', month: 'short' }) || g.last }) : ''].filter(Boolean).join(', ') : t('Nothing yet.')} />
      ))}
    </Panel>
  );
}

const W = 280, H = 48, PAD = 6, DAYS = 14;
const MOOD_LABEL: [keyof Omit<Mood, 'day'>, string][] = [['mood', t('Mood')], ['energy', t('Energy')]];

// One line of 1 to 5 readings over the last 14 days; the drawing is for the eye, the words under it say the latest reading.
function Spark({ rows, name, label, today }: { rows: Mood[]; name: 'mood' | 'energy'; label: string; today: string }) {
  const at = (day: string) => DAYS - 1 - Math.round((Date.parse(today) - Date.parse(day)) / 864e5);
  const pts = rows.filter((r) => r[name] !== null).map((r) => [PAD + (at(r.day) / (DAYS - 1)) * (W - 2 * PAD), H - PAD - (((r[name] as number) - 1) / 4) * (H - 2 * PAD)]);
  const last = rows.filter((r) => r[name] !== null).at(-1);
  if (!last) return null;
  return (
    <div className="abt-spark">
      <span className="abt-spark-l">{label}</span>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={t('{what}: {n} of 5 on {day}, the latest reading in the last 2 weeks.', { what: label, n: last[name] as number, day: fmt.date(last.day + 'T12:00', { day: 'numeric', month: 'short' }) || last.day })}>
        <polyline points={pts.map((p) => p.join(',')).join(' ')} fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
        {pts.map((p, i) => <circle key={i} cx={p[0]} cy={p[1]} r="2.5" fill="currentColor" />)}
      </svg>
    </div>
  );
}

// Mood and energy from your journal lines (1 to 5), the last two weeks. Only the numbers are read, never the words.
function MoodLine({ rows, today }: { rows: Mood[]; today: string }) {
  return (
    <Panel title={t('Mood and energy, last 2 weeks')} id="about-mood">
      {rows.length
        ? <div className="abt-sparks">{MOOD_LABEL.map(([k, l]) => <Spark key={k} rows={rows} name={k} label={l} today={today} />)}</div>
        : <Empty kind="first">{t('Nothing yet. Tell an AI app how your day felt, and Keepfold keeps the numbers.')}</Empty>}
    </Panel>
  );
}

function About({ d }: { d: Data }) {
  useEffect(() => setEdition(d.edition), [d.edition]);
  return (
    <>
      <Edition d={d} />
      <Goals d={d} />
      {!!d.gaps?.length && <Gaps rows={d.gaps} />}
      {!!d.today && <MoodLine rows={d.mood ?? []} today={d.today} />}
      <ThenAndNow />
      <HowIWork rows={d.how ?? []} edit={(body, said) => aboutDo('/api/playbooks/how', body, said)} />
      {!!d.starters?.length && <StarterPacks rows={d.starters} />}
      <Playbooks d={d} />
    </>
  );
}

export const aboutScreen = (d: Data) => <About d={d} />;
