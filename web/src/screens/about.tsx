import { useEffect, useRef, useState } from 'react';
import { Panel, Empty, Button, Choices } from '../settings/ui';
import { Row as SettingsRow } from '../kit';
import { post, setEdition } from '../actions';
import { toast } from '../feedback';
import { t, tn } from '../i18n';
import { peekSection, putSection } from '../lifecycle';
import { HowIWork, type How } from './how';
import { EDITIONS } from '../state';
import '../about.css';

/* R9 About you (INVENTORY R9, S-5). Goal text, playbook titles and summaries (and, in how.tsx, task words and tool names) are untrusted: they are set as text, never as markup.
   Each board's Save is the quiet button until the board has unsaved edits, then the board's primary (aboutLit). A save's answer may
   carry picks, goals and edition: it replaces the cached section answer (putSection), so nothing asks the app a second time. */
type Goal = { id: string; text: string };
type Playbook = { id: string; title: string; summary: string; ticked?: boolean };
type Data = { picks: string[]; edition: string; goals: Goal[]; max_chars: number; playbooks: Playbook[]; how?: How[] };

// PLAN 13.1 screen 1: the six picks (app.js WG_PICKS)
const WG_PICKS: [string, string][] = [['student', t('I’m a student')], ['learning', t('Learning something new')], ['working', t('Working on something')],
  ['research', t('Researching')], ['goals', t('I have goals to reach')], ['remember', t('I want my AI apps to remember me')]];

async function aboutDo(path: string, body: unknown, said?: string): Promise<boolean> {
  const r = await post<Partial<Data>>(path, body);
  if (!r) return false;
  const old = peekSection('about') as Data;
  putSection('about', { ...old, ...(r.picks && { picks: r.picks }), ...(r.goals && { goals: r.goals }), ...(r.edition && { edition: r.edition }), ...(r.how && { how: r.how }) });
  if (r.edition) setEdition(r.edition);
  if (said) toast.ok(said);
  return true;
}

// quiet until the board has unsaved edits, then primary
const lit = (dirty: boolean) => (dirty ? 'primary' : 'quiet');

function Edition({ d }: { d: Data }) {
  const [ed, setEd] = useState(d.edition);
  const same = ed === d.edition;
  const save = <Button className="abt-save" variant={lit(!same)} disabled={same} aria-label={t('Save: What you use Keepfold for')}
    onClick={() => aboutDo('/api/about/edition', { edition: ed }, t('Saved. Home changes the next time you open it.'))}>{t('Save')}</Button>;
  return (
    <Panel title={t('What you use Keepfold for')} id="about-edition" action={save}>
      <p className="abt-help">{t('This changes Home, the screens and the tools your AI apps are offered. Your notes and history stay exactly as they are, and switching back brings everything back.')}</p>
      <div className="abt-chips">
        <Choices kind="one" cards label={t('What will you use Keepfold for?')} value={ed} onChange={setEd}
          options={EDITIONS.map(([id, label]) => ({ value: id, label, id: 'about-ed-' + id }))} />
      </div>
      <p className="abt-help" id="about-ed-what">{EDITIONS.find((x) => x[0] === ed)?.[2]}</p>
      <div className="abt-foot" />
    </Panel>
  );
}

function Picks({ d }: { d: Data }) {
  const [picks, setPicks] = useState(d.picks);
  const same = picks.length === d.picks.length && picks.every((p, i) => p === d.picks[i]);
  const save = <Button className="abt-save" variant={lit(!same)} disabled={same} aria-label={t('Save picks: What brings you here')}
    onClick={() => aboutDo('/api/about/picks', { picks }, t('Saved.'))}>{t('Save picks')}</Button>;
  return (
    <Panel title={t('What brings you here')} id="about-picks" action={save}>
      <p className="abt-help">{t('Your picks only choose the order of Home. AI apps never see them.')}</p>
      <div className="abt-chips">
        <Choices kind="many" label={t('What brings you to Keepfold?')} value={picks}
          onToggle={(id, on) => setPicks(on ? [...picks, id] : picks.filter((p) => p !== id))}
          options={WG_PICKS.map(([id, label]) => ({ value: id, label, id: 'about-pick-' + id }))} />
      </div>
      <div className="abt-foot" />
    </Panel>
  );
}

function GoalEdit({ g, max, done }: { g: Goal; max: number; done: () => void }) {
  const [text, setText] = useState(g.text);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), []);
  return (
    <SettingsRow
      label={<input ref={ref} id="about-goal-edit" className="st-in abt-in" type="text" value={text} maxLength={max} spellCheck aria-label={t('Reword this goal')}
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
        label={<input id="about-goal-new" className="st-in abt-in" type="text" value={text} maxLength={d.max_chars} spellCheck placeholder={t('Clear the GATE exam by Feb 2027')}
          aria-label={t('Add a goal')} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); void add(); } }} />}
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
        <SettingsRow key={p.id} label={<b data-user-content>{p.title}</b>} detail={<span data-user-content>{p.summary}</span>}
          check={{ id: 'about-pb-' + p.id, checked: ticks.has(p.id), quiet: true,
            onChange: (on) => setTicks((o) => { const n = new Set(o); if (on) n.add(p.id); else n.delete(p.id); return n; }) }} />
      ))}
    </Panel>
  );
}

function About({ d }: { d: Data }) {
  useEffect(() => setEdition(d.edition), [d.edition]);
  return (
    <>
      <Edition d={d} />
      <Picks d={d} />
      <Goals d={d} />
      <HowIWork rows={d.how ?? []} edit={(body, said) => aboutDo('/api/playbooks/how', body, said)} />
      <Playbooks d={d} />
    </>
  );
}

export const aboutScreen = (d: Data) => <About d={d} />;
