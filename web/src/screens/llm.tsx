import { Collapsible } from '@base-ui/react/collapsible';
import { Progress } from '@base-ui/react/progress';
import { Radio } from '@base-ui/react/radio';
import { RadioGroup } from '@base-ui/react/radio-group';
import { Select } from '@base-ui/react/select';
import { Check, ChevronDown, ChevronRight } from 'lucide-react';
import { useEffect, useState } from 'react';
import { State } from '../Board';
import Button from '../Button';
import ExtLink from '../ExtLink';
import IndexCard from '../IndexCard';
import SettingsRow from '../SettingsRow';
import Torn from '../Torn';
import { job, post } from '../actions';
import { confirmDialog, toast } from '../feedback';
import { cancelJob, jobs, type Job, type JobView } from '../job';
import { LastAction } from '../lastaction';
import { useStore } from '../store';
import { RCard } from './rcard';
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

const gb = (b?: number | null) => (b ? `${(b / 1e9).toFixed(1)} GB` : '');
// a runner's state in the same words on this page and in Setup (wizard.runner_state)
const RSTATE: Record<string, string> = { running: 'running', stopped: 'installed, not running', not_installed: 'not installed' };
// the 2B is offered on every computer; the 4B and 9B only under More sizes, with this line
const LARGER = 'Larger: slower to download and needs a strong laptop (16 GB RAM with 8 GB free, or 8 GB of graphics memory)';

type Opt = { value: string; label: string; soft?: boolean };
/** One Select: `groups` have a label (a runner) or none (the first line). The id goes on the trigger, which says `name`. */
export function Pick({ id, name, value, onChange, groups }: { id: string; name: string; value: string; onChange: (v: string) => void; groups: { label?: string; items: Opt[] }[] }) {
  const flat = groups.flatMap((g) => g.items);
  const item = (o: Opt) => (
    <Select.Item key={o.value} value={o.value} className="select-item" data-opt={o.value}>
      <Select.ItemIndicator className="select-check"><Check size={14} strokeWidth={2} aria-hidden="true" /></Select.ItemIndicator>
      <Select.ItemText>{o.label}</Select.ItemText>
    </Select.Item>
  );
  return (
    <Select.Root value={value} items={flat.map((o) => ({ value: o.value, label: o.label }))} onValueChange={(v) => onChange(v as string)}>
      <Select.Trigger id={id} className="select" aria-label={name}>
        <Select.Value />
        <Select.Icon><ChevronDown size={16} strokeWidth={1.75} aria-hidden="true" /></Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Positioner className="select-pos" sideOffset={4} alignItemWithTrigger={false}>
          <Select.Popup className="select-popup">
            <Select.List>
              {groups.map((g, i) => (g.label ? (
                <Select.Group key={g.label}>
                  <Select.GroupLabel className="select-group">{g.label}</Select.GroupLabel>
                  {g.items.map(item)}
                </Select.Group>
              ) : <div key={i}>{g.items.map(item)}</div>))}
            </Select.List>
          </Select.Popup>
        </Select.Positioner>
      </Select.Portal>
    </Select.Root>
  );
}

const reload = () => loadSection('llm');
const RSTATE_NAME = { ollama: 'Ollama', lmstudio: 'LM Studio' } as const;

function Runner({ d }: { d: Data }) {
  const ollama = d.ollama ?? null;
  return (
    <RCard title="Runner" id="llm-runner">
      <SettingsRow state={<State s={ollama === null ? 'off' : 'ok'} />} label="Ollama"
        value={ollama === null ? RSTATE[d.ollama_state ?? ''] ?? d.ollama_state : `${ollama.length} models`}
        detail="Recommended. Keepfold uses it whenever it answers on this computer; set it up under Setup, Local model." />
      <SettingsRow state={<State s={d.lms ? 'ok' : 'off'} />} label="LM Studio" value={d.lms ? 'found' : 'not found'}
        detail={d.lms || 'The alternative runner, with its own model library.'}
        actions={d.lms ? undefined : <ExtLink href="https://lmstudio.ai/download" name="Get LM Studio, opens a website">Get LM Studio</ExtLink>} />
      <SettingsRow state={<State s={d.server_port ? 'ok' : 'off'} />} label="LM Studio server" value={d.server_port ? `on, port ${d.server_port}` : 'off'} detail="Starts by itself when a model loads." />
      <SettingsRow state={<State s={d.loaded?.length ? 'ok' : 'off'} />} label="Loaded now" value={d.loaded?.length ? d.loaded.join(', ') : 'nothing'} detail="LM Studio unloads a model after 10 idle minutes." />
    </RCard>
  );
}

/* ---- a pull in progress, said from the job's own words: the step's percentage if it reports one, else the runner's last output line (Ollama
   prints "45% 1.4 GB/3.0 GB 35 MB/s 1m23s"). Only fixed shapes are read out of it; anything else is a bar with no end. ---- */
const SECS: Record<string, number> = { h: 3600, m: 60, s: 1 };
function left(sec: number | null | undefined): string {
  return sec == null ? '' : sec < 60 ? ', less than a minute left' : sec < 3600 ? `, about ${Math.round(sec / 60)} min left` : `, about ${Math.round(sec / 3600)} h left`;
}
export function pullOf(j: Job): { pct: number | null; text: string } {
  const p = j.progress;
  if (p) return { pct: p.pct, text: `${p.pct}%${left(p.eta_s)}` };
  const line = j.line || '';
  const pct = /(\d{1,3})%/.exec(line), sz = /([\d.]+)\s*([KMG]B)\s*\/\s*([\d.]+)\s*([KMG]B)/.exec(line), t = /((?:\d+[hms])+)\s*$/.exec(line);
  const sec = t ? [...t[1].matchAll(/(\d+)([hms])/g)].reduce((n, m) => n + Number(m[1]) * SECS[m[2]], 0) : null;
  const of = sz ? (sz[2] === sz[4] ? `${sz[1]} of ${sz[3]} ${sz[4]}` : `${sz[1]} ${sz[2]} of ${sz[3]} ${sz[4]}`) : pct ? `${pct[1]}%` : '';
  return { pct: pct ? Math.min(100, Number(pct[1])) : null, text: of ? of + left(sec) : 'Starting the download' };
}
const pulling = (v: JobView | null) => (v && v.j.running && v.j.section === 'llm' && v.j.name.startsWith('Downloading ') ? v.j : null);

function PullBar({ j, name }: { j: Job; name: string }) {
  const { pct, text } = pullOf(j);
  return (
    <div className="lm-pull" role="status">
      <Progress.Root value={pct} aria-label={`Downloading ${name}`} className="lm-bar">
        <Progress.Track className="lm-track"><Progress.Indicator className="lm-fill" /></Progress.Track>
      </Progress.Root>
      <div className="lm-pull-t">
        <span className="num">{text}</span>
        {j.cancellable && <Button variant="quiet" aria-label={`Cancel the download of ${name}`} onClick={cancelJob}>Cancel</Button>}
      </div>
    </div>
  );
}

const about = (bytes?: number | null) => (bytes ? `about ${Math.max(1, Math.round(bytes / 1e9))} GB` : '');

function Model({ d }: { d: Data }) {
  const ollama = d.ollama ?? [], lms = d.models ?? [];
  // every chat model already installed, in either runner (embedding models left out by the server)
  const choices: (Choice & { size: string })[] = [
    ...ollama.map((n) => ({ model: n, runner: 'ollama' as const, size: (d.sizes ?? []).find((o) => o.ollama === n)?.size ?? '' })),
    ...lms.map((m) => ({ model: m.key, runner: 'lmstudio' as const, size: about(m.size) })),
  ];
  const at = (() => {
    const i = choices.findIndex((c) => c.model === d.model && c.runner === d.runner);
    return i < 0 ? choices.findIndex((c) => c.model === d.model) : i;
  })();
  const [sel, setSel] = useState(at < 0 ? '' : String(at));
  const [bg, setBg] = useState(d.background_model ?? '');
  useEffect(() => setSel(at < 0 ? '' : String(at)), [at]);
  useEffect(() => setBg(d.background_model ?? ''), [d.background_model]);
  const view = useStore(jobs).view;
  const pull = pulling(view), pullName = pull ? pull.name.slice('Downloading '.length) : '';
  const chosen = sel === '' ? null : choices[Number(sel)] ?? null;
  const none = !chosen;
  const saved = (r: unknown) => { if (r) { toast.ok('Saved.'); void reload(); } };
  // an optional second model for imports and site descriptions, which run while you are away
  const names = [...new Set(choices.map((c) => c.model))];
  const bgOpts: Opt[] = [{ value: '', label: 'Same as the model above' }, ...names.map((n) => ({ value: n, label: n }))];
  if (d.background_model && !names.includes(d.background_model)) bgOpts.push({ value: d.background_model, label: `${d.background_model} (not found now)`, soft: true });
  const acts = (
    <>
      <Button variant="primary" disabled={none} aria-describedby={none ? 'llm-need' : undefined}
        onClick={async () => saved(await post('/api/llm/settings', { model: chosen!.model, runner: chosen!.runner }))}>Save choice</Button>
      <Button disabled={none || chosen?.runner !== 'lmstudio'} aria-describedby={none ? 'llm-need' : undefined} onClick={() => job('/api/llm/load', { model: chosen!.model })}>Load</Button>
      <Button disabled={none} aria-describedby={none ? 'llm-need' : undefined} onClick={() => job('/api/llm/test', {})}>Test</Button>
    </>
  );
  const dot = (
    <span className="rdot"><Radio.Indicator className="rdot-i" /></span>
  );
  return (
    <>
      {choices.length > 0 && (
        <RadioGroup id="llm-model" className="lm-group" aria-label="Model" value={sel} onValueChange={(v) => setSel(v as string)}>
          {choices.map((c, i) => {
            const on = sel === String(i), inUse = i === at;
            return (
              <IndexCard key={`${c.runner}/${c.model}`} className={'lm-card' + (on ? ' lm-on' : '')} data-runner={c.runner}
                head={(
                  <Radio.Root value={String(i)} data-opt={String(i)} className="lm-head" aria-labelledby={`lm-n-${i}`} aria-describedby={c.size ? `lm-s-${i}` : undefined}>
                    {dot}
                    <span className="lm-name" id={`lm-n-${i}`}>{c.model}</span>
                    {c.size && <span className="callno" id={`lm-s-${i}`}>{c.size}</span>}
                  </Radio.Root>
                )}>
                <div className="lm-state">
                  <span className="lm-dl"><Check size={16} strokeWidth={2} aria-hidden="true" />{`Downloaded in ${RSTATE_NAME[c.runner]}`}</span>
                  {inUse && <span className="lm-use">{d.enabled ? 'In use' : 'Chosen'}</span>}
                </div>
                {pull && pullName === c.model && <PullBar j={pull} name={pullName} />}
                {on && <div className="lm-acts">{acts}</div>}
              </IndexCard>
            );
          })}
          {pull && !choices.some((c) => c.model === pullName) && (
            <IndexCard className="lm-card" head={<div className="lm-head lm-head-off"><span className="rdot" aria-hidden="true" /><span className="lm-name">{pullName}</span>{(d.sizes ?? []).find((o) => o.ollama === pullName) && <span className="callno">{(d.sizes ?? []).find((o) => o.ollama === pullName)!.size}</span>}</div>}>
              <PullBar j={pull} name={pullName} />
            </IndexCard>
          )}
        </RadioGroup>
      )}
      <RCard title="Model settings" id="llm-model-board" note={d.model ? `chosen: ${d.model}` : 'none chosen'}>
        {d.error && <SettingsRow label={<span className="taken"><Torn />{`Not used: ${d.error}`}</span>} />}
        {choices.length === 0 && <SettingsRow label="No models installed yet. Download an Ollama model below, or set one up under Setup, Local model." />}
        <SettingsRow label="Installed models"
          detail={<>
            <span className="block">Pick a model above; Save choice keeps it. Load is for LM Studio models: it starts LM Studio and loads the model. Ollama loads its models by itself. Test sends one made-up sentence and shows the answer and time. <ExtLink href="https://lmstudio.ai/models" name="Get models in LM Studio, opens a website">Get models</ExtLink> in LM Studio, or download an Ollama model below.</span>
            {none && <span id="llm-need" className="block">Choose a model first.</span>}
          </>}
          actions={none ? acts : undefined} />
        <SettingsRow id="llm-on" label="Use the local model"
          detail="On: Keepfold may start LM Studio and load the chosen model, and the browse import asks it for short summaries of your private pages. Off: the browse import uses rules and the search model only; Chat still uses a model that is already running."
          check={{ checked: d.enabled === true, onChange: async (v) => {
            const r = await post('/api/llm/settings', { enabled: v });
            if (!r) return false;
            toast.ok(v ? 'Local model on.' : 'Local model off.');
            void reload();
            return true;
          } }} />
        <SettingsRow label="Model for background work (optional)"
          detail="Browsing imports and site descriptions run while you are away, so a larger, slower model can do them better (for example a 9B model while Chat uses a 2B one). If it does not answer, the model above is used. Two models can sit in memory at once, so with 8 GB of graphics memory or less, leave this as the same model."
          actions={<>
            <Pick id="llm-bg" name="Model for background work" value={bg} onChange={setBg} groups={[{ items: bgOpts }]} />
            <Button aria-label="Save: Model for background work" onClick={async () => saved(await post('/api/llm/settings', { background_model: bg }))}>Save</Button>
          </>} />
      </RCard>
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
      <p className="lm-foot" id="llm-foot">{name ? `Models run in ${name}, which ${up ? 'is running' : 'is not running'}.` : 'No runner is chosen yet.'}</p>
      <Collapsible.Root className="lm-runners" open={open} onOpenChange={setOpen}>
        <Collapsible.Trigger className="btn btn-quiet lm-trigger" id="llm-runners-trigger">
          <ChevronRight className="foldlist-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
          Runners
        </Collapsible.Trigger>
        <Collapsible.Panel keepMounted>
          <Runner d={d} />
        </Collapsible.Panel>
      </Collapsible.Root>
    </>
  );
}

const Num = ({ children }: { children: string }) => <span className="num">{children}</span>;

function Download({ d }: { d: Data }) {
  const [name, setName] = useState('');
  const [more, setMore] = useState(moreOpen);
  const rec = d.recommend, hw = d.hardware;
  const fill = (o: Size) => { setName(o.ollama); document.getElementById('llm-pull')?.focus(); };
  const use = (o: Size, primary = false) => <Button variant={primary ? 'primary' : 'secondary'} onClick={() => fill(o)}><span>{`Use ${o.ollama} (`}<Num>{o.size}</Num>{')'}</span></Button>;
  const larger = (d.sizes ?? []).filter((o) => rec && o.id !== rec.id);
  const pull = async () => {
    const v = name.trim();
    if (!v) { toast('Type a model name first.'); return; }
    const r = await post<{ name: string; size: string; source: string }>('/api/llm/size', { name: v });
    if (r) confirmDialog({ title: `Download ${r.name}?`, ok: 'Download', body: <p className="soft">{`${r.size}, from ${r.source}.`}</p>, run: () => job('/api/llm/pull', { name: r.name }) });
  };
  return (
    <RCard title="Download an Ollama model" id="llm-download">
      {hw && rec && <SettingsRow label="This computer" value={`${hw.label}: ${rec.label} suits it`} actions={use(rec, true)} />}
      {larger.length > 0 && (
        <Collapsible.Root className="foldlist-in" open={more} onOpenChange={(o) => { moreOpen = o; setMore(o); }}>
          <Collapsible.Trigger className="btn btn-quiet more-trigger">
            <ChevronRight className="foldlist-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
            More sizes
          </Collapsible.Trigger>
          <Collapsible.Panel id="llm-more">
            {larger.map((o) => <SettingsRow key={o.id} label={o.label} value={<Num>{o.size}</Num>} detail={`${o.tradeoff} ${LARGER}`} actions={use(o)} />)}
          </Collapsible.Panel>
        </Collapsible.Root>
      )}
      <SettingsRow id="llm-pull-row" label="Model name"
        detail={<>A name from <ExtLink href="https://ollama.com/library" name="ollama.com/library, opens a website">ollama.com/library</ExtLink>, like qwen3.5:2b. Ollama must be running. Cloud models are refused.</>}
        actions={<>
          <input id="llm-pull" className="field-in" type="text" value={name} placeholder="qwen3.5:4b" spellCheck={false} autoComplete="off" aria-label="Model name" onChange={(e) => setName(e.target.value)} />
          <Button onClick={pull}>Download</Button>
        </>} />
    </RCard>
  );
}
let moreOpen = false; // More sizes stays as it was left across a redraw (app.js more.llm)

function Llm({ d }: { d: Data }) {
  if (!d.available) {
    return <RCard title="Local model"><p className="pad soft">Not available in this version yet.</p></RCard>;
  }
  return (
    <>
      {d.hardware?.label && <p className="lm-hw"><span>This laptop</span><span className="num">{d.hardware.label}</span></p>}
      <Model d={d} />
      <RunnerFoot d={d} />
      <Download d={d} />
      <LastAction section="llm" />
    </>
  );
}

export const llmScreen = (d: Data) => <Llm d={d} />;
