import { Collapsible } from '@base-ui/react/collapsible';
import { Radio } from '@base-ui/react/radio';
import { RadioGroup } from '@base-ui/react/radio-group';
import { Check, ChevronRight } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { State } from '../Board';
import Button from '../Button';
import ExtLink from '../ExtLink';
import IndexCard from '../IndexCard';
import NewTodayDot from '../NewTodayDot';
import Pre from '../Pre';
import SettingsRow from '../SettingsRow';
import StepBar from '../StepBar';
import { job, post } from '../actions';
import { announce, confirmDialog, savePulse, toast } from '../feedback';
import { jobs } from '../job';
import { LastAction } from '../lastaction';
import { loadSection } from '../lifecycle';
import { route } from '../route';
import { useStore } from '../store';
import { ClaudeSteps, Field, Filled, LARGER, NavLink, RESTART_DESKTOP, RSTATE, RUNNER, TextInput, cap, gb, planThenApply, shape } from '../setup/common';
import { heard, heardWhen, isToday, same, useCalls } from '../setup/calls';
import { HistoryBody } from '../setup/history';
import { reload, setOpened, skip, ui, vaultJob } from '../setup/state';
import { openWelcome } from '../setup/welcome';

/* R5 Setup (INVENTORY R5, S-4): a progress bar, then one board per step in the server's order, then "Try it". The first undone
   step and any the user opened are unfolded; a step that goes done folds shut and the next one unfolds. Behaviour is app.js's
   renderSetup: every action is a Setup route or job, and every state is /api/setup's answer. The history cards and guide are
   setup/history.tsx; the notes-folder job's toast and the guide's job are setup/state.ts. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type D = any;

const STEP_DESC: Record<string, string> = { vault: 'The folder where your notes live.', connect: 'Let Claude, Cursor and others read and add to it.',
  history: 'Old AI chats, notes and calendars.', llm: 'A small AI on this computer for Chat.', finish: 'Ask a first question and see what Keepfold knows.' };
const TITLES: Record<string, string> = { vault: 'Notes folder', embed: 'Search model', connect: 'Connect AI apps', history: 'Add your history (optional)', llm: 'Local model (optional)', finish: 'Try it' };
const SEARCH_WORDS: Record<string, [string, string]> = {
  fast: ['English first.', 'Licence: MIT.'],
  meaning: ['Better at meaning, and at Hindi, Malayalam and many other languages.', 'Licence: Apache 2.0, with Gemma\'s prohibited use policy.'],
};

const Tag = ({ children }: { children: ReactNode }) => <span className="tag">{children}</span>;
const REASON = 'Set up the notes folder first.';

/* ---- Notes folder ---- */
function VaultStep({ d }: { d: D }) {
  const moved = d.vault.moved, gi = d.git;
  const initial: string = moved ? '' : d.vault.path || d.vault.default;
  const [path, setPath] = useState(initial);
  useEffect(() => setPath(initial), [initial]);
  const showGit = gi && !gi.found && gi.enabled !== false;
  return (
    <>
      {moved && <SettingsRow state={<State s="warn" />} label="Did you move your notes folder?" detail={`Keepfold used ${d.vault.path}, which is not there any more. Paste the folder’s new location below, or a new folder to start an empty notes folder.`} />}
      <div className="pad">
        <Field id="vault-path" label="The folder for your notes" help="Keepfold adds its own folders and a history there, and never changes notes you already have. Obsidian can open it too.">
          <TextInput id="vault-path" value={path} placeholder={moved ? 'The folder’s new location' : undefined} onChange={(e) => setPath(e.target.value)} />
          <Button variant="primary" onClick={() => vaultJob(path)}>Use this folder</Button>
        </Field>
      </div>
      {showGit && (
        <SettingsRow label="Git (history and undo)" value="not installed" detail="Without git, Keepfold keeps no history of your notes folder, so undo does nothing. Free."
          actions={gi.install.run ? (
            <>
              <Button onClick={() => job('/api/setup/git', {})}>{`Install Git (${gi.install.size}, via ${gi.install.source})`}</Button>
              <ExtLink href={gi.install.license} name="License, opens a website">License</ExtLink>
            </>
          ) : <ExtLink href={gi.install.page} name="Get Git, opens a website">Get Git</ExtLink>} />
      )}
      {showGit && !gi.install.run && gi.install.show && <div className="pad"><span className="soft">Run this yourself:</span><Pre text={gi.install.show} /></div>}
    </>
  );
}

/* ---- Search model ---- */
function EmbedStep({ d }: { d: D }) {
  const e = d.embed;
  const choice = (p: D) => {
    const [what, lic] = SEARCH_WORDS[p.id] || ['', ''];
    const go = () => job('/api/setup/embed', { preset: p.id });
    const use = () => (p.id === 'meaning' && e.ram_gb != null && e.ram_gb < 8
      ? confirmDialog({ title: p.name, ok: 'Use it anyway', run: go, body: <p className="soft">{`This computer has ${e.ram_gb} GB of memory. Best for meaning is meant for 8 GB or more and may slow the computer while it builds its index.`}</p> })
      : go());
    return (
      <SettingsRow key={p.id} label={<>{p.name}{p.id === 'fast' && <Tag>default</Tag>}</>}
        detail={<>{`${what} ${cap(p.size)} to download and ${p.ram} of memory.`}<span className="block">{p.id === 'meaning'
          ? <ExtLink href={p.licence_url} name={`${lic.replace(/\.$/, '')}, opens a website`}>{lic}</ExtLink> : lic}</span></>}
        actions={e.in_use === p.id ? <State s="ok" word="In use" /> : <Button aria-label={`Use this model: ${p.name}`} onClick={use}>Use this model</Button>} />
    );
  };
  return (
    <>
      <p className="pad soft">Keepfold finds your notes by meaning with a model that runs on this computer. Pick the one that suits it.</p>
      {e.line && (
        <div className="pad status" role="status">
          <p>{e.line}</p>
          {e.retry && <Button variant="quiet" onClick={() => job('/api/setup/embed', { preset: e.retry })}>Try again</Button>}
        </div>
      )}
      {!e.busy && <>{e.presets.map(choice)}<p className="pad soft">Writing in Hindi or Malayalam? Best for meaning finds those notes much better.</p></>}
      <SettingsRow label="Index my notes" value={e.indexed ? `indexed ${e.indexed}` : 'not yet'} detail="Reads every note once so search by meaning can find it. Safe to stop and run again."
        actions={<Button disabled={!(e.done && d.vault.done)} onClick={() => job('/api/setup/index', {})}>Index my notes</Button>} />
    </>
  );
}

/* ---- Connect AI apps ---- */
function ConnectStep({ d, on, todo }: { d: D; on: D[]; todo: D[] }) {
  const names = todo.map((t) => t.label).join(', ');
  const want = Object.fromEntries(todo.map((t) => [t.id, true]));
  const blocked = !d.vault.done;
  return (
    <>
      <SettingsRow label={todo.length ? `Found: ${names}` : 'No other AI app found'}
        detail={<>This is what lets Claude and your other AI apps know you. Keepfold adds itself to each app’s settings; you see the exact files first, and each one is backed up.{todo.length > 0 && blocked && <span id="connect-need" className="block">{REASON}</span>}</>}
        actions={todo.length ? <Button variant="primary" disabled={blocked} aria-describedby={blocked ? 'connect-need' : undefined}
          onClick={() => planThenApply(want, () => job('/api/connect/apply', { want }))}>{`Connect ${names}`}</Button>
          : on.length ? undefined : <ExtLink href="https://claude.ai/download" name="Get Claude Desktop, opens a website">Get Claude Desktop</ExtLink>} />
      <SettingsRow label="Choose apps one by one" detail="Add or remove single apps, and see what each change does." actions={<NavLink to="connect" variant="quiet">Open Connect AI apps</NavLink>} />
      <ClaudeSteps d={d} />
    </>
  );
}

/* ---- Local model ---- */
function RadioRow({ o, rec, have }: { o: D; rec: boolean; have: boolean }) {
  return (
    <Radio.Root value={o.id} data-id={o.id} className="rrow">
      <span className="rdot"><Radio.Indicator className="rdot-i" /></span>
      <span className="rbody">
        <span className="rline"><span className="rname">{o.label}</span><span className="num">{o.size}</span>{rec && <Tag>Recommended</Tag>}{have && <span className="rdone"><Filled />downloaded</span>}</span>
        <span className="rnote soft">{o.tradeoff}</span>
        {!rec && <span className="rnote soft">{LARGER}</span>}
      </span>
    </Radio.Root>
  );
}

function LlmStep({ d }: { d: D }) {
  const st = useStore(ui);
  const rn = d.runner, md = d.model, inst = rn.install;
  if (!md.options.length) return <p className="pad soft">Not available from this app yet.</p>; // an empty answer: no models to offer
  const rec = md.options.find((o: D) => o.id === md.recommend);
  const model: string = st.model ?? md.recommend;
  const runner: string = st.runner ?? (rn.ollama.found || rn.ollama.serving ? 'ollama' : rn.lmstudio.found ? 'lmstudio' : 'ollama');
  const m = md.options.find((o: D) => o.id === model) || md.options[0];
  const larger = model !== md.recommend;
  const open = st.more || larger;
  const runners: [string, string, boolean][] = [['ollama', 'Ollama', rn.ollama.found || rn.ollama.serving], ['lmstudio', 'LM Studio', rn.lmstudio.found]];
  const runnerOk = runners.find((x) => x[0] === runner)![2];
  const haveIt = runner === 'ollama' ? m.have.ollama : m.have.lmstudio;
  const src = runner === 'ollama' ? 'ollama.com' : 'LM Studio’s catalogue';
  const start = (id: string, name: string) => <Button aria-label={`Start: ${name}`} onClick={() => job('/api/setup/start', { runner: id })}>Start</Button>;
  const have: D[] = md.installed || [];
  const inUse = (x: D) => x.model === d.test.model && x.runner === d.test.runner;
  return (
    <>
      {have.length > 0 && (
        <>
          <p className="pad soft">{`You already have ${have.length === 1 ? 'a model' : `${have.length} models`} Keepfold can use. Use one, and nothing more downloads.`}</p>
          {have.map((x) => {
            const name = [x.name, x.params, gb(x.size)].filter(Boolean).join(', ');
            return (
              <SettingsRow key={`${x.runner}/${x.model}`} label={name} value={RUNNER[x.runner] + (inUse(x) ? ', in use' : '')}
                actions={inUse(x) ? <Button variant="quiet" aria-label={`Test: ${name}`} onClick={() => job('/api/llm/test', {})}>Test</Button>
                  : <Button aria-label={`Use this one: ${name}`} onClick={async () => {
                    if (!(await post('/api/llm/settings', { model: x.model, runner: x.runner, enabled: true }))) return;
                    setOpened('llm', true); // stays open for the Test
                    toast.ok(`Using ${name}. Test it next.`);
                    void reload();
                  }}>Use this one</Button>} />
            );
          })}
          <p className="pad soft">Or download a new one:</p>
        </>
      )}
      <SettingsRow label={<>Ollama<Tag>Recommended</Tag></>} value={RSTATE[rn.ollama.state]} detail="Runs AI models on this computer. Free."
        actions={rn.ollama.state === 'stopped' ? start('ollama', 'Ollama') : rn.ollama.found || rn.done ? undefined // a runner works: no second one
          : inst.run ? <><Button onClick={() => job('/api/setup/install', {})}>{`Install Ollama (${inst.size}, via ${inst.source})`}</Button>
            <ExtLink href={inst.license} name="License, opens a website">License</ExtLink></>
            : <ExtLink href={inst.page} name="Get Ollama, opens a website">Get Ollama</ExtLink>} />
      {!rn.ollama.found && !rn.done && <div className="pad"><span className="soft">{inst.run ? 'The button runs:' : 'Run this yourself:'}</span><Pre text={inst.run ? inst.run.join(' ') : inst.show || inst.page} /></div>}
      <SettingsRow label="LM Studio" value={RSTATE[rn.lmstudio.state]} detail="An app with its own model library; Keepfold uses its lms command."
        actions={rn.lmstudio.state === 'stopped' ? start('lmstudio', 'LM Studio') : rn.lmstudio.found ? undefined : <ExtLink href={rn.lmstudio.page} name="I’ll use LM Studio, opens a website">I’ll use LM Studio</ExtLink>} />
      <p className="pad soft">Optional: skip this to run Keepfold on rules and the search model only. A model is a download of several GB.</p>
      <SettingsRow label="This computer" value={md.hardware.label} detail="The size a model can use well depends on this." />
      <div className="pad">
        <RadioGroup className="rlist" aria-label="Model size" value={model} onValueChange={(v) => ui.set({ model: v as string })}>
          <RadioRow o={rec} rec have={rec.have.ollama || rec.have.lmstudio} />
          <Collapsible.Root open={open} onOpenChange={(o) => { ui.set({ more: o }); if (!o && larger) ui.set({ model: md.recommend }); }}>
            <Collapsible.Trigger className="btn btn-quiet more-trigger" id="m-more-trigger"><ChevronRight className="foldlist-chev" size={16} strokeWidth={1.75} aria-hidden="true" />More sizes</Collapsible.Trigger>
            <Collapsible.Panel id="m-more">
              {md.options.filter((o: D) => o.id !== md.recommend).map((o: D) => <RadioRow key={o.id} o={o} rec={false} have={o.have.ollama || o.have.lmstudio} />)}
            </Collapsible.Panel>
          </Collapsible.Root>
        </RadioGroup>
      </div>
      <div className="pad">
        <div className="runners">
          <span id="runner-l" className="soft">Runner:</span>
          <RadioGroup className="rline-h" aria-labelledby="runner-l" value={runner} onValueChange={(v) => ui.set({ runner: v as string })}>
            {runners.map(([id, label, ok]) => (
              <label key={id} className="rlab"><Radio.Root value={id} data-id={id} disabled={!ok} className="rdot"><Radio.Indicator className="rdot-i" /></Radio.Root>{label + (ok ? '' : ' (not found)')}</label>
            ))}
          </RadioGroup>
        </div>
        <div className="inline">
          <Button variant="primary" disabled={!runnerOk} aria-describedby="m-help"
            onClick={() => job('/api/setup/model', { model: m.id, runner })}>{`Set up ${m.label}` + (haveIt ? ' (downloaded)' : ` (${m.size}, from ${src})`)}</Button>
        </div>
        <p id="m-help" className="help">{runnerOk ? 'Downloads it here with progress (Cancel stops it), then sends one made-up sentence and turns the local model on when it answers.' : 'Install or start a runner first (above).'}</p>
      </div>
    </>
  );
}

/* ---- Try it ---- */
function FinishStep({ d, on }: { d: D; on: D[] }) {
  const names = on.map((t) => t.label).join(', ');
  return (
    <>
      <div className="pad">
        <p className="soft">{on.length ? `Restart ${names} first, so it loads Keepfold.${on.some((t) => t.id === 'claude-desktop') ? ' ' + RESTART_DESKTOP : ''} Then try these in Claude:` : 'Connect an AI app first (above) and restart it. Then try these in Claude:'}</p>
        <ol className="how prompts">{d.first_prompts.map((x: string) => <li key={x}><Pre text={x} fail="Copy failed; select the prompt and copy it." /></li>)}</ol>
        <p className="help">This step never gets a check mark: Keepfold cannot see your chats in Claude. When Claude answers one of these using Keepfold, you are set.</p>
      </div>
      <ClaudeSteps d={d} />
      <SettingsRow label="Chat" detail="Or ask about your notes here, with a model on this computer." actions={<NavLink to="chat">Open Chat</NavLink>} />
      <SettingsRow label="Browsing" detail="Bring in your browser history, privately." actions={<NavLink to="browse" variant="quiet" name="Open Browsing">Open</NavLink>} />
    </>
  );
}

/* ---- one step's board: the band, then a body that folds shut when the step is done and unfolds when it is current ---- */
function StepBoard({ id, num, done, skipped, first, d, desc, children }: { id: string; num: number; done: boolean; skipped: boolean; first: string; d: D; desc?: string; children: ReactNode }) {
  const st = useStore(ui);
  const name = TITLES[id], title = name.replace(' (optional)', ''), optional = title !== name;
  const cur = id === first;
  const collapsed = !cur && !st.opened.has(id); // one step at a time: the current one, plus any the user opened
  const was = id === 'connect' && !!d.connect_skipped;
  return (
    <IndexCard as="section" className="board step rc" id={`step-${id}`} aria-labelledby={`step-${id}-h`} data-collapsed={collapsed ? '' : undefined} data-current={cur ? '' : undefined} data-done={done ? '' : undefined}
      head={(
      <div className="board-band step-band">
        <span className="step-mark" aria-hidden="true">{done ? <Check size={16} strokeWidth={2.5} aria-hidden="true" /> : num}</span>
        <div className="step-t">
          <div className="step-h"><h2 id={`step-${id}-h`}>{title}</h2>{optional && <Tag>Optional</Tag>}</div>
          <p className="step-d">{desc || STEP_DESC[id]}</p>
        </div>
        <span className="board-note step-note">{done ? 'Done' : skipped ? 'Skipped' : null}</span>
        {collapsed ? (
          <Button aria-label={`${done ? 'Edit' : 'Open'}: ${title}`} onClick={() => { setOpened(id, true); return id === 'connect' ? skip(id, false, was) : undefined; }}>{done ? 'Edit' : 'Open'}</Button>
        ) : !done && id !== 'finish' && !skipped ? (
          <Button variant="quiet" aria-label={`Skip: ${title}`} onClick={() => { setOpened(id, false); return skip(id, true, was); }}>Skip</Button>
        ) : done || skipped ? (
          <Button variant="quiet" aria-label={`Hide: ${title}`} onClick={() => setOpened(id, false)}>Hide</Button>
        ) : null}
      </div>
      )}>
      <div className="step-fold" inert={collapsed}><div className="step-in">{children}</div></div>
    </IndexCard>
  );
}

/* ---- The first call: do one real thing and watch it land. Not a checklist. With no AI app connected it says what to do next; with one it
   waits for that app's first call (the X-ray's, read every few seconds) and, the moment it lands, says so once with the save pulse. ---- */
function FirstCall({ d, on }: { d: D; on: D[] }) {
  const seen = useCalls(on.length > 0);
  const t0 = useRef(Date.now());
  const ref = useRef<HTMLDivElement>(null);
  const last = (seen ?? []).filter((x) => on.some((t) => same(x.client, t))).flatMap((x) => x.calls).sort((a, b) => (a.ts < b.ts ? 1 : -1))[0];
  const fresh = !!last && new Date(last.ts).getTime() >= t0.current;
  const lastTs = last?.ts;
  useEffect(() => {
    if (!last || !fresh) return;
    savePulse(ref.current);
    announce(heard(last)); // after the pulse, whose own "Saved" would otherwise be what is read
  }, [lastTs, fresh]); // eslint-disable-line react-hooks/exhaustive-deps
  const names = on.map((t) => t.label).join(', ');
  const go = () => { setOpened('connect', true); document.getElementById('step-connect')?.scrollIntoView({ block: 'start' }); };
  return (
    <IndexCard as="section" className="board rc first-call" id="first-call" aria-labelledby="first-call-h" ref={ref}
      head={<div className="board-band"><h2 id="first-call-h">Your first call</h2></div>}>
      <div className="fc-body" role="status">
        {!on.length ? (
          <p>Connect one AI app, then ask it something, and its first call lands here live. <Button variant="quiet" onClick={go}>Go to Connect AI apps</Button></p>
        ) : last ? (
          <>
            {isToday(last.ts) ? <NewTodayDot on="paper">{heard(last)}</NewTodayDot> : <p className="fc-line"><Filled />{heardWhen(last)}</p>}
            <NavLink to="xray" variant="quiet">{`Show what ${last.client} got`}</NavLink>
          </>
        ) : (
          <>
            <p>{`Waiting for ${names} to call Keepfold. Restart it so it loads Keepfold, then ask:`}</p>
            {d.first_prompts[0] && <Pre text={d.first_prompts[0]} fail="Copy failed; select the prompt and copy it." />}
          </>
        )}
      </div>
    </IndexCard>
  );
}

function Setup({ d }: { d: D }) {
  const st = useStore(ui);
  const cn: D[] = d.connect, on = cn.filter((t) => t.connected), todo = cn.filter((t) => t.detected && !t.connected);
  const done: Record<string, boolean> = { vault: d.vault.done, embed: d.embed.done, connect: on.length > 0,
    history: d.history.done || Object.values(d.imports).some((x) => (x as D).count), llm: d.test.done };
  const skipped = (id: string) => (id === 'connect' ? !!d.connect_skipped : st.skipped.has(id));
  const first: string = d.order.find((k: string) => !done[k] && !skipped(k)) || 'finish';
  const ids: string[] = [...d.order, 'finish'];
  const n = d.order.filter((k: string) => done[k]).length, total = ids.length;
  // a step that goes done on a redraw is said through the live region ("Notes folder done")
  const was = useRef<Record<string, boolean> | null>(null);
  useEffect(() => {
    if (was.current) for (const k of d.order) if (done[k] && !was.current[k]) announce(`${TITLES[k].replace(' (optional)', '')} done`);
    was.current = { ...done };
  });
  // while the search model downloads, Setup reads its state again every few seconds (the card's status line)
  const jv = useStore(jobs).view;
  const look = useRef(0);
  useEffect(() => {
    if (jv?.j.running && jv.j.name === 'Downloading the search model' && route.get().current === 'setup' && Date.now() - look.current >= 4000) {
      look.current = Date.now();
      void loadSection('setup');
    }
  }, [jv]);
  const bodies: Record<string, ReactNode> = {
    vault: <VaultStep d={d} />, embed: <EmbedStep d={d} />, connect: <ConnectStep d={d} on={on} todo={todo} />,
    history: d.vault.done ? <HistoryBody d={d} /> : <p className="pad soft">{REASON}</p>, llm: <LlmStep d={d} />, finish: <FinishStep d={d} on={on} />,
  };
  return (
    <>
      <p className="setup-egress">
        Only the lines an AI app you connect asks for, and anything you switch on yourself, leave this computer. <NavLink to="xray" variant="quiet">What AI apps were told</NavLink> lists each one.
      </p>
      <div className="setup-top">
        <StepBar done={n} total={total} label={`${n} of ${total} done`} name="Setup progress" />
        <Button variant="quiet" id="welcome-open" onClick={() => openWelcome(1)}>Show the welcome guide</Button>
      </div>
      <FirstCall d={d} on={on} />
      {ids.map((id, i) => (
        <StepBoard key={id} id={id} num={i + 1} done={!!done[id]} skipped={skipped(id)} first={first} d={d}
          desc={id === 'embed' ? `Find notes by meaning. A download of ${d.embed.size}, once.` : undefined}>{bodies[id]}</StepBoard>
      ))}
      <LastAction section="setup" />
    </>
  );
}

export const setupScreen = (d: D) => <Setup d={shape(d)} />;
