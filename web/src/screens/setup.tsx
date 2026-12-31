import { Collapsible } from '@base-ui/react/collapsible';
import { RadioGroup } from '@base-ui/react/radio-group';
import { Check, ChevronRight } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ChoiceCard, State, Row as SettingsRow } from '../kit';
import { Button, ExtLink, Lit, Pre, Steps, lead as leads } from '../settings/ui';
import { StartButton } from '../StartButton';
import { job, post } from '../actions';
import { announce, confirmDialog, savePulse, toast } from '../feedback';
import { jobs } from '../job';
import { LastAction } from '../lastaction';
import { loadSection } from '../lifecycle';
import { tn, t, tr } from '../i18n';
import { route } from '../route';
import { useStore } from '../store';
import { ClaudeSteps, Field, Filled, LARGER, NavLink, RESTART_DESKTOP, RSTATE, RUNNER, TextInput, cap, gb, planThenApply, shape } from '../setup/common';
import { heard, heardWhen, isToday, same, useCalls } from '../setup/calls';
import { HistoryBody } from '../setup/history';
import { Languages } from '../setup/languages';
import { reload, setOpened, skip, ui, vaultJob } from '../setup/state';
import { openWelcome, wg } from '../setup/welcome';

/* R5 Setup (INVENTORY R5, S-4): a progress bar, then one board per step in the server's order, then "Try it". The first undone
   step and any the user opened are unfolded (only the current step's button is primary); a step that goes done folds shut and the next one unfolds. Behaviour is app.js's
   renderSetup: every action is a Setup route or job, and every state is /api/setup's answer. The history cards and guide are
   setup/history.tsx; the notes-folder job's toast and the guide's job are setup/state.ts. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type D = any;

const STEP_DESC: Record<string, string> = { vault: t('The folder where your notes live.'), connect: t('Let Claude, Cursor and others read and add to it.'),
  history: t('Old AI chats, notes and calendars.'), llm: t('A small AI on this computer for Chat.'), finish: t('Ask a first question and see what Keepfold knows.') };
const TITLES: Record<string, string> = { vault: t('Notes folder'), embed: t('Search model'), connect: t('Connect AI apps'), history: t('Add your history'), llm: t('Local model'), finish: t('Try it') };
const OPTIONAL = new Set(['history', 'llm']); // their title carries an Optional tag
const SEARCH_WORDS: Record<string, [string, string]> = {
  fast: [t('English first.'), t('Licence: MIT.')],
  meaning: [t('Better at meaning, and at Hindi, Malayalam and many other languages.'), t("Licence: Apache 2.0, with Gemma's prohibited use policy.")],
};

const Tag = ({ children }: { children: ReactNode }) => <span className="st-tag">{children}</span>;
const REASON = t('Set up the notes folder first.');

/* ---- Notes folder ---- */
function VaultStep({ d, lead }: { d: D; lead: boolean }) {
  const moved = d.vault.moved, gi = d.git;
  const initial: string = moved ? '' : d.vault.path || d.vault.default;
  const [path, setPath] = useState(initial);
  useEffect(() => setPath(initial), [initial]);
  const showGit = gi && !gi.found && gi.enabled !== false;
  return (
    <>
      {moved && <SettingsRow state={<State s="warn" />} label={t('Did you move your notes folder?')} detail={t('Keepfold used {path}, which is not there any more. Paste the folder’s new location below, or a new folder to start an empty notes folder.', { path: d.vault.path })} />}
      {d.disk && <SettingsRow state={<State s="warn" />} label={d.disk.label} value={d.disk.value} detail={d.disk.detail} />}
      <div className="pad">
        <Field id="vault-path" label={t('The folder for your notes')} help={t('Keepfold adds its own folders and a history there, and never changes notes you already have. Obsidian can open it too.')}>
          <TextInput id="vault-path" value={path} placeholder={moved ? t('The folder’s new location') : undefined} onChange={(e) => setPath(e.target.value)} />
          <StartButton variant={leads(lead)} onClick={() => vaultJob(path)}>{t('Use this folder')}</StartButton>
        </Field>
      </div>
      {showGit && (
        <SettingsRow label={t('Git (history and undo)')} value={t('not installed')} detail={t('Without git, Keepfold keeps no history of your notes folder, so undo does nothing. Free.')}
          actions={gi.install.run ? (
            <>
              <StartButton onClick={() => job('/api/setup/git', {})}>{t('Install Git ({size}, via {source})', { size: gi.install.size, source: gi.install.source })}</StartButton>
              <ExtLink href={gi.install.license} name={t('License, opens a website')}>{t('License')}</ExtLink>
            </>
          ) : <ExtLink href={gi.install.page} name={t('Get Git, opens a website')}>{t('Get Git')}</ExtLink>} />
      )}
      {showGit && !gi.install.run && gi.install.show && <div className="pad"><span className="soft">{t('Run this yourself:')}</span><Pre text={gi.install.show} /></div>}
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
      ? confirmDialog({ title: p.name, ok: t('Use it anyway'), run: go, body: <p className="soft">{t('This computer has {gb} GB of memory. Best for meaning is meant for 8 GB or more and may slow the computer while it builds its index.', { gb: e.ram_gb })}</p> })
      : go());
    return (
      <SettingsRow key={p.id} label={<>{p.name}{p.id === 'fast' && <Tag>{t('default')}</Tag>}</>}
        detail={<>{t('{what} {size} to download and {ram} of memory.', { what, size: cap(p.size), ram: p.ram })}<span className="block">{p.id === 'meaning'
          ? <ExtLink href={p.licence_url} name={t('{name}, opens a website', { name: lic.replace(/\.$/, '') })}>{lic}</ExtLink> : lic}</span></>}
        actions={e.in_use === p.id ? <State s="ok" word={t('In use')} /> : <Button aria-label={t('Use this model: {name}', { name: p.name })} onClick={use}>{t('Use this model')}</Button>} />
    );
  };
  return (
    <>
      <p className="pad soft">{t('Keepfold finds your notes by meaning with a model that runs on this computer. Pick the one that suits it.')}</p>
      {e.line && (
        <div className="pad status" role="status">
          <p>{e.line}</p>
          {e.retry && <StartButton variant="quiet" onClick={() => job('/api/setup/embed', { preset: e.retry })}>{t('Try again')}</StartButton>}
        </div>
      )}
      {!e.busy && e.languages && <Languages e={e} />}
      {!e.busy && <>{e.presets.map(choice)}<p className="pad soft">{t('Writing in Hindi or Malayalam? Best for meaning finds those notes much better.')}</p></>}
      <SettingsRow label={t('Index my notes')} value={e.indexed ? t('indexed {n}', { n: String(e.indexed) }) : t('not yet')} detail={t('Reads every note once so search by meaning can find it. Safe to stop and run again.')}
        actions={<StartButton disabled={!(e.done && d.vault.done)} onClick={() => job('/api/setup/index', {})}>{t('Index my notes')}</StartButton>} />
    </>
  );
}

/* ---- Connect AI apps ---- */
function ConnectStep({ d, on, todo, lead }: { d: D; on: D[]; todo: D[]; lead: boolean }) {
  const names = todo.map((a) => a.label).join(', ');
  const want = Object.fromEntries(todo.map((a) => [a.id, true]));
  const blocked = !d.vault.done;
  return (
    <>
      <SettingsRow label={todo.length ? t('Found: {names}', { names }) : t('No other AI app found')}
        detail={<>{t('This is what lets Claude and your other AI apps know you. Keepfold adds itself to each app’s settings; you see the exact files first, and each one is backed up.')}{todo.length > 0 && blocked && <span id="connect-need" className="block">{REASON}</span>}</>}
        actions={todo.length ? <StartButton variant={leads(lead)} disabled={blocked} aria-describedby={blocked ? 'connect-need' : undefined}
          onClick={() => planThenApply(want, () => job('/api/connect/apply', { want }))}>{t('Connect {names}', { names })}</StartButton>
          : on.length ? undefined : <ExtLink href="https://claude.ai/download" name={t('Get Claude Desktop, opens a website')}>{t('Get Claude Desktop')}</ExtLink>} />
      <SettingsRow label={t('Choose apps one by one')} detail={t('Add or remove single apps, and see what each change does.')} actions={<NavLink to="connect" variant="quiet">{t('Open Connect AI apps')}</NavLink>} />
      <ClaudeSteps d={d} />
    </>
  );
}

/* ---- Local model ---- */
function RadioRow({ o, rec, have }: { o: D; rec: boolean; have: boolean }) {
  return (
    <ChoiceCard value={o.id} data-id={o.id}
      heading={<span className="rline"><span className="rname">{o.label}</span><span className="num">{o.size}</span>{rec && <Tag>{t('Recommended')}</Tag>}{have && <span className="rdone"><Filled />{t('downloaded')}</span>}</span>}
      detail={<><span className="block">{o.tradeoff}</span>{!rec && <span className="block">{LARGER}</span>}</>} />
  );
}

function LlmStep({ d, lead }: { d: D; lead: boolean }) {
  const st = useStore(ui);
  const rn = d.runner, md = d.model, inst = rn.install;
  if (!md.options.length) return <p className="pad soft">{t('Not available from this app yet.')}</p>; // an empty answer: no models to offer
  const rec = md.options.find((o: D) => o.id === md.recommend);
  const model: string = st.model ?? md.recommend;
  const runner: string = st.runner ?? (rn.ollama.found || rn.ollama.serving ? 'ollama' : rn.lmstudio.found ? 'lmstudio' : 'ollama');
  const m = md.options.find((o: D) => o.id === model) || md.options[0];
  const larger = model !== md.recommend;
  const open = st.more || larger;
  const runners: [string, string, boolean][] = [['ollama', 'Ollama', rn.ollama.found || rn.ollama.serving], ['lmstudio', 'LM Studio', rn.lmstudio.found]];
  const runnerOk = runners.find((x) => x[0] === runner)![2];
  const haveIt = runner === 'ollama' ? m.have.ollama : m.have.lmstudio;
  const src = runner === 'ollama' ? 'ollama.com' : t('LM Studio’s catalogue');
  const start = (id: string, name: string) => <StartButton aria-label={t('Start: {name}', { name })} onClick={() => job('/api/setup/start', { runner: id })}>{t('Start')}</StartButton>;
  const have: D[] = md.installed || [];
  const inUse = (x: D) => x.model === d.test.model && x.runner === d.test.runner;
  return (
    <>
      {have.length > 0 && (
        <>
          <p className="pad soft">{tn(have.length, 'You already have a model Keepfold can use. Use one, and nothing more downloads.', 'You already have {n} models Keepfold can use. Use one, and nothing more downloads.')}</p>
          {have.map((x) => {
            const name = [x.name, x.params, gb(x.size)].filter(Boolean).join(', ');
            return (
              <SettingsRow key={`${x.runner}/${x.model}`} label={name} value={inUse(x) ? t('{runner}, in use', { runner: RUNNER[x.runner] }) : RUNNER[x.runner]}
                actions={inUse(x) ? <StartButton variant="quiet" aria-label={t('Test: {name}', { name })} onClick={() => job('/api/llm/test', {})}>{t('Test')}</StartButton>
                  : <Button aria-label={t('Use this one: {name}', { name })} onClick={async () => {
                    if (!(await post('/api/llm/settings', { model: x.model, runner: x.runner, enabled: true }))) return;
                    setOpened('llm', true); // stays open for the Test
                    toast.ok(t('Using {name}. Test it next.', { name }));
                    void reload();
                  }}>{t('Use this one')}</Button>} />
            );
          })}
          <p className="pad soft">{t('Or download a new one:')}</p>
        </>
      )}
      <SettingsRow label={<>Ollama<Tag>{t('Recommended')}</Tag></>} value={RSTATE[rn.ollama.state]} detail={t('Runs AI models on this computer. Free.')}
        actions={rn.ollama.state === 'stopped' ? start('ollama', 'Ollama') : rn.ollama.found || rn.done ? undefined // a runner works: no second one
          : inst.run ? <><StartButton onClick={() => job('/api/setup/install', {})}>{t('Install Ollama ({size}, via {source})', { size: inst.size, source: inst.source })}</StartButton>
            <ExtLink href={inst.license} name={t('License, opens a website')}>{t('License')}</ExtLink></>
            : <ExtLink href={inst.page} name={t('Get Ollama, opens a website')}>{t('Get Ollama')}</ExtLink>} />
      {!rn.ollama.found && !rn.done && <div className="pad"><span className="soft">{inst.run ? t('The button runs:') : t('Run this yourself:')}</span><Pre text={inst.run ? inst.run.join(' ') : inst.show || inst.page} /></div>}
      <SettingsRow label="LM Studio" value={RSTATE[rn.lmstudio.state]} detail={t('An app with its own model library; Keepfold uses its lms command.')}
        actions={rn.lmstudio.state === 'stopped' ? start('lmstudio', 'LM Studio') : rn.lmstudio.found ? undefined : <ExtLink href={rn.lmstudio.page} name={t('I’ll use LM Studio, opens a website')}>{t('I’ll use LM Studio')}</ExtLink>} />
      <p className="pad soft">{t('Optional: skip this to run Keepfold on rules and the search model only. A model is a download of several GB.')}</p>
      <SettingsRow label={t('This computer')} value={md.hardware.label} detail={t('The size a model can use well depends on this.')} />
      <div className="pad">
        <RadioGroup className="rlist" aria-label={t('Model size')} value={model} onValueChange={(v) => ui.set({ model: v as string })}>
          <div className="k-choices"><RadioRow o={rec} rec have={rec.have.ollama || rec.have.lmstudio} /></div>
          <Collapsible.Root open={open} onOpenChange={(o) => { ui.set({ more: o }); if (!o && larger) ui.set({ model: md.recommend }); }}>
            <Collapsible.Trigger className="st-more" id="m-more-trigger"><ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />{t('More sizes')}</Collapsible.Trigger>
            <Collapsible.Panel id="m-more">
              <div className="k-choices">{md.options.filter((o: D) => o.id !== md.recommend).map((o: D) => <RadioRow key={o.id} o={o} rec={false} have={o.have.ollama || o.have.lmstudio} />)}</div>
            </Collapsible.Panel>
          </Collapsible.Root>
        </RadioGroup>
      </div>
      <div className="pad">
        <div className="runners">
          <span id="runner-l" className="soft">{t('Runner:')}</span>
          <RadioGroup className="k-choices" aria-labelledby="runner-l" value={runner} onValueChange={(v) => ui.set({ runner: v as string })}>
            {runners.map(([id, label, ok]) => <ChoiceCard key={id} value={id} data-id={id} disabled={!ok} heading={ok ? label : t('{name} (not found)', { name: label })} />)}
          </RadioGroup>
        </div>
        <div className="inline">
          <StartButton variant={leads(lead)} disabled={!runnerOk} aria-describedby="m-help"
            onClick={() => job('/api/setup/model', { model: m.id, runner })}>{haveIt ? t('Set up {model} (downloaded)', { model: m.label }) : t('Set up {model} ({size}, from {src})', { model: m.label, size: m.size, src })}</StartButton>
        </div>
        <p id="m-help" className="help">{runnerOk ? t('Downloads it here with progress (Cancel stops it), then sends one made-up sentence and turns the local model on when it answers.') : t('Install or start a runner first (above).')}</p>
      </div>
    </>
  );
}

/* ---- Try it ---- */
function FinishStep({ d, on }: { d: D; on: D[] }) {
  const names = on.map((a) => a.label).join(', ');
  return (
    <>
      <div className="pad">
        <p className="soft">{on.length ? t('Restart {names} first, so it loads Keepfold.{extra} Then try these in Claude:', { names, extra: on.some((x) => x.id === 'claude-desktop') ? ' ' + RESTART_DESKTOP : '' }) : t('Connect an AI app first (above) and restart it. Then try these in Claude:')}</p>
        <ol className="how prompts">{d.first_prompts.map((x: string) => <li key={x}><Pre text={x} fail={t('Copy failed; select the prompt and copy it.')} /></li>)}</ol>
        <p className="help">{t('This step never gets a check mark: Keepfold cannot see your chats in Claude. When Claude answers one of these using Keepfold, you are set.')}</p>
      </div>
      <ClaudeSteps d={d} />
      <SettingsRow label={t('Chat')} detail={t('Or ask about your notes here, with a model on this computer.')} actions={<NavLink to="chat">{t('Open Chat')}</NavLink>} />
      <SettingsRow label={t('Browsing')} detail={t('Bring in your browser history, privately.')} actions={<NavLink to="browse" variant="quiet" name={t('Open Browsing')}>{t('Open')}</NavLink>} />
    </>
  );
}

/* ---- one step's board: the band, then a body that folds shut when the step is done and unfolds when it is current ---- */
function StepBoard({ id, num, done, skipped, first, d, desc, children }: { id: string; num: number; done: boolean; skipped: boolean; first: string; d: D; desc?: string; children: ReactNode }) {
  const st = useStore(ui);
  const title = TITLES[id], optional = OPTIONAL.has(id);
  const cur = id === first;
  const collapsed = !cur && !st.opened.has(id); // one step at a time: the current one, plus any the user opened
  const was = id === 'connect' && !!d.connect_skipped;
  return (
    <section className="k-tile st-panel st-step" data-tone="card" id={`step-${id}`} aria-labelledby={`step-${id}-h`} data-collapsed={collapsed ? '' : undefined} data-current={cur ? '' : undefined} data-done={done ? '' : undefined}>
      <div className="st-head st-step-band">
        <span className="step-mark" aria-hidden="true">{done ? <Check size={16} strokeWidth={2.5} aria-hidden="true" /> : num}</span>
        <div className="step-t">
          <div className="step-h"><h2 id={`step-${id}-h`} className="t-title">{title}</h2>{optional && <Tag>{t('Optional')}</Tag>}</div>
          <p className="step-d">{desc || STEP_DESC[id]}</p>
        </div>
        <span className="st-note step-note">{done ? t('Done') : skipped ? t('Skipped') : id === 'finish' ? t('Not counted') : null}</span>
        {collapsed ? (
          <Button aria-label={done ? t('Edit: {title}', { title }) : t('Open: {title}', { title })} onClick={() => { setOpened(id, true); return id === 'connect' ? skip(id, false, was) : undefined; }}>{done ? t('Edit') : t('Open')}</Button>
        ) : !done && id !== 'finish' && !skipped ? (
          <Button variant="quiet" aria-label={t('Skip: {title}', { title })} onClick={() => { setOpened(id, false); return skip(id, true, was); }}>{t('Skip')}</Button>
        ) : done || skipped ? (
          <Button variant="quiet" aria-label={t('Hide: {title}', { title })} onClick={() => setOpened(id, false)}>{t('Hide')}</Button>
        ) : null}
      </div>
      <div className="step-fold" inert={collapsed}><div className="step-in">{children}</div></div>
    </section>
  );
}

/* ---- The first call: do one real thing and watch it land. Not a checklist. With no AI app connected it says what to do next; with one it
   waits for that app's first call (the X-ray's, read every few seconds) and, the moment it lands, says so once with the save pulse. ---- */
function FirstCall({ d, on }: { d: D; on: D[] }) {
  const seen = useCalls(on.length > 0);
  const t0 = useRef(Date.now());
  const ref = useRef<HTMLElement>(null);
  const last = (seen ?? []).filter((x) => on.some((a) => same(x.client, a))).flatMap((x) => x.calls).sort((a, b) => (a.ts < b.ts ? 1 : -1))[0];
  const fresh = !!last && new Date(last.ts).getTime() >= t0.current;
  const lastTs = last?.ts;
  useEffect(() => {
    if (!last || !fresh) return;
    savePulse(ref.current);
    if (!wg.get().open) announce(heard(last)); // after the pulse, whose own "Saved" would otherwise be what is read; the open welcome guide says it itself
  }, [lastTs, fresh]); // eslint-disable-line react-hooks/exhaustive-deps
  const names = on.map((a) => a.label).join(', ');
  const go = () => { setOpened('connect', true); document.getElementById('step-connect')?.scrollIntoView({ block: 'start' }); };
  return (
    <section className="k-tile st-panel first-call" data-tone="card" id="first-call" aria-labelledby="first-call-h" ref={ref}>
      <div className="st-head"><h2 id="first-call-h" className="t-title">{t('Your first call')}</h2></div>
      <div className="fc-body" role="status">
        {!on.length ? (
          <>
            <p>{t('Connect one AI app, then ask it something, and its first call lands here live.')}</p>
            <Button variant="quiet" onClick={go}>{t('Go to Connect AI apps')}</Button>
          </>
        ) : last ? (
          <>
            {isToday(last.ts) ? <Lit>{heard(last)}</Lit> : <p className="fc-line"><Filled />{heardWhen(last)}</p>}
            <NavLink to="xray" variant="quiet">{t('Show what {client} got', { client: last.client })}</NavLink>
          </>
        ) : (
          <>
            <p>{t('Waiting for {names} to call Keepfold. Restart it so it loads Keepfold, then ask:', { names })}</p>
            {d.first_prompts[0] && <Pre text={d.first_prompts[0]} fail={t('Copy failed; select the prompt and copy it.')} />}
          </>
        )}
      </div>
    </section>
  );
}

function Setup({ d }: { d: D }) {
  const st = useStore(ui);
  const cn: D[] = d.connect, on = cn.filter((a) => a.connected), todo = cn.filter((a) => a.detected && !a.connected);
  const done: Record<string, boolean> = { vault: d.vault.done, embed: d.embed.done, connect: on.length > 0,
    history: d.history.done || Object.values(d.imports).some((x) => (x as D).count), llm: d.test.done };
  const skipped = (id: string) => (id === 'connect' ? !!d.connect_skipped : st.skipped.has(id));
  const first: string = d.order.find((k: string) => !done[k] && !skipped(k)) || 'finish';
  const ids: string[] = [...d.order, 'finish'];
  const n = d.order.filter((k: string) => done[k]).length, total = d.order.length;
  // a step that goes done on a redraw is said through the live region ("Notes folder done")
  const was = useRef<Record<string, boolean> | null>(null);
  useEffect(() => {
    if (was.current) for (const k of d.order) if (done[k] && !was.current[k]) announce(t('{title} done', { title: TITLES[k] }));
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
    vault: <VaultStep d={d} lead={first === 'vault'} />, embed: <EmbedStep d={d} />, connect: <ConnectStep d={d} on={on} todo={todo} lead={first === 'connect'} />,
    history: d.vault.done ? <HistoryBody d={d} /> : <p className="pad soft">{REASON}</p>, llm: <LlmStep d={d} lead={first === 'llm'} />, finish: <FinishStep d={d} on={on} />,
  };
  return (
    <>
      <p className="setup-egress">
        {tr('Only the lines an AI app you connect asks for, and anything you switch on yourself, leave this computer. {link} lists each one.', { link: <NavLink to="xray" variant="quiet">{t('What AI apps were told')}</NavLink> })}
      </p>
      <div className="setup-top">
        <Steps done={n} total={total} label={t('{n} of {total} done', { n: String(n), total: String(total) })} name={t('Setup progress')} />
        <Button variant="quiet" id="welcome-open" onClick={() => openWelcome(1)}>{t('Show the welcome guide')}</Button>
      </div>
      <FirstCall d={d} on={on} />
      {ids.map((id, i) => (
        <StepBoard key={id} id={id} num={i + 1} done={!!done[id]} skipped={skipped(id)} first={first} d={d}
          desc={id === 'embed' ? t('Find notes by meaning. A download of {size}, once.', { size: d.embed.size }) : undefined}>{bodies[id]}</StepBoard>
      ))}
      <LastAction section="setup" />
    </>
  );
}

export const setupScreen = (d: D) => <Setup d={shape(d)} />;
