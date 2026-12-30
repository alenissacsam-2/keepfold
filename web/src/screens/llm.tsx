import { Collapsible } from '@base-ui/react/collapsible';
import { AppLogo } from '../logos';
import { Progress } from '@base-ui/react/progress';
import { RadioGroup } from '@base-ui/react/radio-group';
import { ChevronRight } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ChoiceCard, Input, ProgressBtn, State, Tile, Row as SettingsRow } from '../kit';
import { Button, Pick, type Opt, ExtLink, Alert, Panel } from '../settings/ui';
import { job, post } from '../actions';
import { SavedMark, confirmDialog, toast, useSaved } from '../feedback';
import { jobLabel } from '../jobnames';
import { cancelJob, jobs, useJobWait, type Job, type JobView } from '../job';
import { LastAction } from '../lastaction';
import { t, tn, tr } from '../i18n';
import { useStore } from '../store';
import './llm.css';
import { loadSection } from '../lifecycle';

/* R7 Local model (INVENTORY R7, S-4): Runner, Model, Download an Ollama model. Rows are SettingsRow; the two pickers are
   Base UI Selects (#llm-model groups the models by runner). Model names come from the runners and are set as text only. */
type Size = { id: string; label: string; ollama: string; size: string; tradeoff: string };
type Data = {
  available?: boolean; enabled?: boolean; runner?: string; model?: string | null; background_model?: string | null;
  lms?: string | null; ollama?: string[] | null; ollama_state?: string; server_port?: number | null; loaded?: string[]; error?: string | null;
  models?: { key: string; name: string; size?: number | null; params?: string }[];
  hardware?: { label?: string }; recommend?: Size; sizes?: Size[];
};
type Choice = { model: string; runner: 'ollama' | 'lmstudio' };

// the ids a model card names its parts by (its name, its size, its state)
const lm = (part: string, i: number) => `lm-${part}-${i}`;
const gb = (b?: number | null) => (b ? `${(b / 1e9).toFixed(1)} GB` : '');
// a runner's state in the same words on this page and in Setup (wizard.runner_state)
const RSTATE: Record<string, string> = { running: t('running'), stopped: t('installed, not running'), not_installed: t('not installed') };
// the 2B is offered on every computer; the 4B and 9B only under More sizes, with this line
const LARGER = t('Larger: slower to download and needs a strong laptop (16 GB RAM with 8 GB free, or 8 GB of graphics memory)');


const reload = () => loadSection('llm');
const RSTATE_NAME = { ollama: 'Ollama', lmstudio: 'LM Studio' } as const;

function Runner({ d }: { d: Data }) {
  const ollama = d.ollama ?? null;
  return (
    <Panel title={t('Runner')} id="llm-runner">
      <SettingsRow state={<State s={ollama === null ? 'off' : 'ok'} />} label={<span className="cn-name"><AppLogo id="ollama" />Ollama</span>}
        value={ollama === null ? RSTATE[d.ollama_state ?? ''] ?? d.ollama_state : tn(ollama.length, '{n} model', '{n} models')}
        detail={t('Recommended. Keepfold uses it whenever it answers on this computer; set it up under Setup, Local model.')} />
      <SettingsRow state={<State s={d.lms ? 'ok' : 'off'} />} label={<span className="cn-name"><AppLogo id="lmstudio" />LM Studio</span>} value={d.lms ? t('found') : t('not found')}
        detail={d.lms || t('The alternative runner, with its own model library.')}
        actions={d.lms ? undefined : <ExtLink href="https://lmstudio.ai/download" name={t('Get LM Studio, opens a website')}>{t('Get LM Studio')}</ExtLink>} />
      <SettingsRow state={<State s={d.server_port ? 'ok' : 'off'} />} label="LM Studio server" value={d.server_port ? t('on, port {port}', { port: String(d.server_port) }) : t('off')} detail={t('Starts by itself when a model loads.')} />
      <SettingsRow state={<State s={d.loaded?.length ? 'ok' : 'off'} />} label={t('Loaded now')} value={d.loaded?.length ? d.loaded.join(', ') : t('nothing')} detail={t('LM Studio unloads a model after 10 idle minutes.')} />
    </Panel>
  );
}

/* ---- a pull in progress, said from the job's own words: the step's percentage if it reports one, else the runner's last output line (Ollama
   prints "45% 1.4 GB/3.0 GB 35 MB/s 1m23s"). Only fixed shapes are read out of it; anything else is a bar with no end. ---- */
const SECS: Record<string, number> = { h: 3600, m: 60, s: 1 };
function left(sec: number | null | undefined): string {
  return sec == null ? '' : sec < 60 ? t(', less than a minute left') : sec < 3600 ? t(', about {n} min left', { n: String(Math.round(sec / 60)) }) : t(', about {n} h left', { n: String(Math.round(sec / 3600)) });
}
function pullOf(j: Job): { pct: number | null; text: string } {
  const p = j.progress;
  if (p) return { pct: p.pct, text: `${p.pct}%${left(p.eta_s)}` };
  const line = j.line || '';
  const pct = /(\d{1,3})%/.exec(line), sz = /([\d.]+)\s*([KMG]B)\s*\/\s*([\d.]+)\s*([KMG]B)/.exec(line), tm = /((?:\d+[hms])+)\s*$/.exec(line);
  const sec = tm ? [...tm[1].matchAll(/(\d+)([hms])/g)].reduce((n, m) => n + Number(m[1]) * SECS[m[2]], 0) : null;
  const of = sz ? (sz[2] === sz[4] ? t('{a} of {b} {unit}', { a: sz[1], b: sz[3], unit: sz[4] }) : t('{a} {ua} of {b} {ub}', { a: sz[1], ua: sz[2], b: sz[3], ub: sz[4] })) : pct ? `${pct[1]}%` : '';
  return { pct: pct ? Math.min(100, Number(pct[1])) : null, text: of ? of + left(sec) : t('Starting the download') };
}
const pulling = (v: JobView | null) => (v && v.j.running && v.j.section === 'llm' && v.j.name.startsWith('Downloading ') ? v.j : null);

function PullBar({ j, name }: { j: Job; name: string }) {
  const { pct, text } = pullOf(j);
  return (
    <div className="lm-pull" role="status">
      <Progress.Root value={pct} aria-label={t('Downloading {name}', { name })} className="lm-bar">
        <Progress.Track className="lm-track"><Progress.Indicator className="lm-fill" /></Progress.Track>
      </Progress.Root>
      <div className="lm-pull-t">
        <span className="num">{text}</span>
        {j.cancellable && <Button variant="quiet" aria-label={t('Cancel the download of {name}', { name })} onClick={cancelJob}>{t('Cancel')}</Button>}
      </div>
    </div>
  );
}

const about = (bytes?: number | null) => (bytes ? t('about {n} GB', { n: String(Math.max(1, Math.round(bytes / 1e9))) }) : '');

/** The background model applies the moment it is picked, with Undo in the toast; a refused pick puts the old one back. */
function Background({ value, opts, set }: { value: string; opts: Opt[]; set: (v: string) => void }) {
  const [on, mark] = useSaved();
  const box = useRef<HTMLSpanElement>(null);
  const put = (v: string) => post('/api/llm/settings', { background_model: v });
  const pick = async (v: string) => {
    const was = value;
    set(v);
    if (!(await put(v))) { set(was); return; }
    mark(box.current);
    toast(t('Saved.'), { kind: 'ok', action: [t('Undo'), () => { set(was); void put(was).then(reload); }] });
    void reload();
  };
  return (
    <>
      <Pick id="llm-bg" name={t('Model for background work')} value={value} onChange={pick} groups={[{ items: opts }]} />
      <span ref={box}><SavedMark on={on} /></span>
    </>
  );
}

type ModelChoice = Choice & { size: string };

/** Every chat model already installed, in either runner (embedding models left out by the server). */
function installedChoices(d: Data): ModelChoice[] {
  return [
    ...(d.ollama ?? []).map((n) => ({ model: n, runner: 'ollama' as const, size: (d.sizes ?? []).find((o) => o.ollama === n)?.size ?? '' })),
    ...(d.models ?? []).map((m) => ({ model: m.key, runner: 'lmstudio' as const, size: about(m.size) })),
  ];
}

/** The index of the model in use: matched by runner too, else by name alone; -1 when none is installed. */
function runningAt(choices: ModelChoice[], d: Data): number {
  const i = choices.findIndex((c) => c.model === d.model && c.runner === d.runner);
  return i < 0 ? choices.findIndex((c) => c.model === d.model) : i;
}

/** The radio list of installed models, each with its state, and a card for a download that is under way. */
function modelCards(d: Data, choices: ModelChoice[], sel: string, at: number, pull: ReturnType<typeof pulling>, acts: ReactNode, pick: (v: string) => void) {
  const pullName = pull ? pull.name.slice('Downloading '.length) : '';
  return (
    <RadioGroup id="llm-model" className="lm-group" aria-label={t('Model')} value={sel} onValueChange={(v) => pick(v as string)}>
      {choices.map((c, i) => {
        const on = sel === String(i), inUse = i === at;
        return (
          <div key={`${c.runner}/${c.model}`} className={'lm-card' + (on ? ' lm-on' : '')} data-runner={c.runner}>
            <ChoiceCard value={String(i)} data-opt={String(i)} className="lm-head" aria-labelledby={lm('n', i)} aria-describedby={(c.size ? [lm('s', i), lm('t', i)] : [lm('t', i)]).join(' ')}>
              <span className="lm-top">
                <span className="lm-name" id={lm('n', i)}>{c.model}</span>
                {c.size && <span className="callno" id={lm('s', i)}>{c.size}</span>}
              </span>
              <span className="lm-state" id={lm('t', i)}>
                <span className="lm-dl">{t('Downloaded in {runner}', { runner: RSTATE_NAME[c.runner] })}</span>
                {inUse && <span className="lm-use">{d.enabled ? t('In use') : t('Chosen')}</span>}
              </span>
            </ChoiceCard>
            {pull && pullName === c.model && <PullBar j={pull} name={pullName} />}
            {on && <div className="lm-acts">{acts}</div>}
          </div>
        );
      })}
      {pull && !choices.some((c) => c.model === pullName) && (
        <Tile className="lm-card">
          <div className="lm-top"><span className="lm-name">{pullName}</span>{(d.sizes ?? []).find((o) => o.ollama === pullName) && <span className="callno">{(d.sizes ?? []).find((o) => o.ollama === pullName)!.size}</span>}</div>
          <PullBar j={pull} name={pullName} />
        </Tile>
      )}
    </RadioGroup>
  );
}

function Model({ d }: { d: Data }) {
  const choices = installedChoices(d);
  const at = runningAt(choices, d);
  const [sel, setSel] = useState(at < 0 ? '' : String(at));
  const [bg, setBg] = useState(d.background_model ?? '');
  useEffect(() => setSel(at < 0 ? '' : String(at)), [at]);
  useEffect(() => setBg(d.background_model ?? ''), [d.background_model]);
  const view = useStore(jobs).view;
  const pull = pulling(view);
  const chosen = sel === '' ? null : choices[Number(sel)] ?? null;
  const none = !chosen;
  // a picked model applies at once, with Undo in the toast (as the background model does); a refused pick puts the old one back
  // the radio moves at once; the choice saves ~500 ms after the last change: one POST and one toast. `from` is the model before the first change, so Undo goes back to it.
  const pend = useRef<{ from: string; v: string } | null>(null), timer = useRef(0);
  const commit = async () => {
    const p = pend.current;
    if (!p) return;
    pend.current = null;
    clearTimeout(timer.current);
    const next = choices[Number(p.v)];
    if (p.v === p.from) return;
    if (!next || !(await post('/api/llm/settings', { model: next.model, runner: next.runner }))) { setSel(p.from); return; }
    const prev = choices[Number(p.from)];
    toast(t('Saved.'), { kind: 'ok', ...(prev && { action: [t('Undo'), () => { setSel(p.from); void post('/api/llm/settings', { model: prev.model, runner: prev.runner }).then(reload); }] }) });
    void reload();
  };
  const commitRef = useRef(commit);
  commitRef.current = commit;
  useEffect(() => () => { if (pend.current) void commitRef.current(); }, []); // leaving inside the 500 ms still saves the pick
  const pickModel = (v: string) => {
    pend.current = { from: pend.current?.from ?? sel, v };
    setSel(v);
    clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void commitRef.current(), 500);
  };
  // an optional second model for imports and site descriptions, which run while you are away
  const names = [...new Set(choices.map((c) => c.model))];
  const bgOpts: Opt[] = [{ value: '', label: t('Same as the model above') }, ...names.map((n) => ({ value: n, label: n }))];
  if (d.background_model && !names.includes(d.background_model)) bgOpts.push({ value: d.background_model, label: t('{name} (not found now)', { name: d.background_model }), soft: true });
  const acts = (
    <>
      <Button disabled={none || chosen?.runner !== 'lmstudio'} aria-describedby={none ? 'llm-need' : undefined} onClick={() => job('/api/llm/load', { model: chosen!.model })}>{t('Load')}</Button>
      <Button disabled={none} aria-describedby={none ? 'llm-need' : undefined} onClick={() => job('/api/llm/test', {})}>{t('Test')}</Button>
    </>
  );
  return (
    <>
      {choices.length > 0 && modelCards(d, choices, sel, at, pull, acts, (v) => void pickModel(v))}
      <Panel title={t('Model settings')} id="llm-model-board" note={d.model ? t('chosen: {model}', { model: d.model }) : t('none chosen')}>
        {d.error && <SettingsRow label={<span className="taken"><Alert />{t('Not used: {error}', { error: d.error })}</span>} />}
        {choices.length === 0 && <SettingsRow label={t('No models installed yet. Download an Ollama model below, or set one up under Setup, Local model.')} />}
        <SettingsRow label={t('Installed models')}
          detail={<>
            <span className="block">{tr('Pick a model above; it is saved at once. Load starts an LM Studio model and Test checks that it answers. {link}', { link: <ExtLink href="https://lmstudio.ai/models" name={t('Get models in LM Studio, opens a website')}>{t('Get models')}</ExtLink> })}</span>
            {none && <span id="llm-need" className="block">{t('Choose a model first.')}</span>}
          </>}
          actions={none ? acts : undefined} />
        <SettingsRow id="llm-on" label={t('Use the local model')}
          detail={t('On: Keepfold may start LM Studio and load the chosen model, and the browse import asks it for short summaries of your private pages. Off: the browse import uses rules and the search model only; Chat still uses a model that is already running.')}
          check={{ switch: true, checked: d.enabled === true, onChange: async (v) => {
            const r = await post('/api/llm/settings', { enabled: v });
            if (!r) return false;
            toast.ok(v ? t('Local model on.') : t('Local model off.'));
            void reload();
            return true;
          } }} />
        <SettingsRow label={t('Model for background work (optional)')}
          detail={t('Browsing imports and site descriptions run while you are away, so a larger, slower model can do them better (for example a 9B model while Chat uses a 2B one). If it does not answer, the model above is used. Two models can sit in memory at once, so with 8 GB of graphics memory or less, leave this as the same model.')}
          actions={<Background value={bg} opts={bgOpts} set={setBg} />} />
      </Panel>
    </>
  );
}

/** The one sentence under the models, and the runner's rows behind a disclosure named by what it holds. */
function RunnerFoot({ d }: { d: Data }) {
  const [open, setOpen] = useState(false);
  const name = d.runner === 'lmstudio' ? 'LM Studio' : d.runner === 'ollama' ? 'Ollama' : '';
  const up = d.runner === 'lmstudio' ? !!d.server_port : d.ollama_state === 'running' || d.ollama != null;
  return (
    <>
      <p className="lm-foot" id="llm-foot">{name ? (up ? t('Models run in {name}, which is running.', { name }) : t('Models run in {name}, which is not running.', { name })) : t('No runner is chosen yet.')}</p>
      <Collapsible.Root className="lm-runners" open={open} onOpenChange={setOpen}>
        <Collapsible.Trigger className="lm-trigger" id="llm-runners-trigger">
          <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
          {t('Runners')}
        </Collapsible.Trigger>
        <Collapsible.Panel keepMounted>
          <Runner d={d} />
        </Collapsible.Panel>
      </Collapsible.Root>
    </>
  );
}

const Num = ({ children }: { children: string }) => <span className="num">{children}</span>;

function Download({ d, lead }: { d: Data; lead: boolean }) {
  const [name, setName] = useState('');
  const [more, setMore] = useState(moreOpen);
  const rec = d.recommend, hw = d.hardware;
  const view = useStore(jobs).view, running = pulling(view); // the Download button is the progress of the pull it started
  const waitFor = useJobWait(), held = !!waitFor && !running; // another job runs: Download waits for it (the server runs one at a time)
  const fill = (o: Size) => { setName(o.ollama); document.getElementById('llm-pull')?.focus(); };
  const use = (o: Size, primary = false) => <Button variant={primary ? 'primary' : 'secondary'} onClick={() => fill(o)}><span>{tr('Use {model} ({size})', { model: o.ollama, size: <Num>{o.size}</Num> })}</span></Button>;
  const larger = (d.sizes ?? []).filter((o) => rec && o.id !== rec.id);
  const pull = async () => {
    const v = name.trim();
    if (!v) { toast(t('Type a model name first.')); return; }
    const r = await post<{ name: string; size: string; source: string }>('/api/llm/size', { name: v });
    if (r) confirmDialog({ title: t('Download {name}?', { name: r.name }), ok: t('Download'), body: <p className="soft">{t('{size}, from {source}.', { size: r.size, source: r.source })}</p>, run: () => job('/api/llm/pull', { name: r.name }) });
  };
  return (
    <Panel title={t('Download an Ollama model')} id="llm-download">
      {hw && rec && <SettingsRow label={t('This computer')} value={t('{hw}: {model} suits it', { hw: hw.label, model: rec.label })} actions={use(rec, lead)} />}
      {larger.length > 0 && (
        <Collapsible.Root className="st-fold" open={more} onOpenChange={(o) => { moreOpen = o; setMore(o); }}>
          <Collapsible.Trigger className="st-more">
            <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
            {t('More sizes')}
          </Collapsible.Trigger>
          <Collapsible.Panel id="llm-more">
            {larger.map((o) => <SettingsRow key={o.id} label={o.label} value={<Num>{o.size}</Num>} detail={t('{tradeoff} {larger}', { tradeoff: o.tradeoff, larger: LARGER })} actions={use(o)} />)}
          </Collapsible.Panel>
        </Collapsible.Root>
      )}
      <SettingsRow id="llm-pull-row" label={t('Model name')}
        detail={tr('A name from {link}, like qwen3.5:2b. Ollama must be running. Cloud models are refused.', { link: <ExtLink href="https://ollama.com/library" name={t('{name}, opens a website', { name: 'ollama.com/library' })}>ollama.com/library</ExtLink> })}
        actions={<>
          <Input id="llm-pull" className="st-in" type="text" value={name} placeholder="qwen3.5:4b" spellCheck={false} autoComplete="off" aria-label={t('Model name')} onChange={(e) => setName(e.target.value)} />
          <ProgressBtn sm busy={!!running} value={running ? pullOf(running).pct : null} ok={view?.kind === 'ok' && view.j.name.startsWith('Downloading ')}
            aria-disabled={held || undefined} // focus stays on it while it waits (a disabled button would drop focus)
            busyLabel={(pct) => (pct == null ? t('Downloading…') : t('Downloading {pct}%', { pct: String(pct) }))} doneLabel={t('Done')}
            onClick={() => { if (!held) void pull(); }}>{waitFor && held ? t('Waiting for {job}', { job: jobLabel(waitFor) }) : t('Download')}</ProgressBtn>
        </>} />
    </Panel>
  );
}
let moreOpen = false; // More sizes stays as it was left across a redraw (app.js more.llm)

function Llm({ d }: { d: Data }) {
  if (!d.available) {
    return <Panel title={t('Local model')}><p className="pad soft">{t('Not available in this version yet.')}</p></Panel>;
  }
  return (
    <>
      {d.hardware?.label && <p className="lm-hw"><span>{t('This laptop')}</span><span className="num">{d.hardware.label}</span></p>}
      <Model d={d} />
      <RunnerFoot d={d} />
      <Download d={d} lead={!(d.ollama?.length || d.models?.length)} />
      <LastAction section="llm" />
    </>
  );
}

export const llmScreen = (d: Data) => <Llm d={d} />;
