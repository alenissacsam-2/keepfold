import { Checkbox } from '@base-ui/react/checkbox';
import { Popover } from '@base-ui/react/popover';
import { Select } from '@base-ui/react/select';
import { Slider } from '@base-ui/react/slider';
import { Check, ChevronsUpDown, Settings2 } from 'lucide-react';
import { useEffect, useState } from 'react';
import { job } from '../actions';
import Button from '../Button';
import { SavedMark, useSaved } from '../feedback';
import { useStore } from '../store';
import { cs, deleteAll, saveSetting, type Settings } from './state';
import type { Job } from '../job';

/* Chat settings (INVENTORY R3): a Base UI Popover from a top-bar button, the same controls in the
   same order as today's `details`, each saved on change with the Saved mark beside it. The open
   state is remembered (cs.setOpen). */
const LENGTHS = [{ label: 'Short', value: 'short' }, { label: 'Normal', value: 'normal' }, { label: 'Long', value: 'long' }];
const PASSAGES = [4, 5, 6, 7, 8, 9, 10, 11, 12].map((n) => ({ label: String(n), value: n }));
const SOURCES: [string, string][] = [['notes', 'Notes and mistakes'], ['chats', 'Saved AI chats'], ['browsing', 'Browsing'], ['private', 'Private notes and browsing']];

function Pick<V extends string | number>({ id, label, items, value, onChange, mark }: {
  id: string; label: string; items: { label: string; value: V }[]; value: V; onChange: (v: V) => void; mark: React.ReactNode;
}) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <div className="ctl">
        <Select.Root items={items} value={value} onValueChange={(v) => v != null && onChange(v)}>
          <Select.Trigger id={id} className="sel">
            <Select.Value />
            <Select.Icon><ChevronsUpDown size={16} strokeWidth={1.75} aria-hidden="true" /></Select.Icon>
          </Select.Trigger>
          <Select.Portal>
            <Select.Positioner className="sel-pos" sideOffset={4} alignItemWithTrigger={false}>
              <Select.Popup className="sel-pop">
                <Select.List>
                  {items.map((i) => (
                    <Select.Item key={i.value} value={i.value} className="sel-item">
                      <Select.ItemIndicator className="sel-ck"><Check size={16} strokeWidth={1.75} aria-hidden="true" /></Select.ItemIndicator>
                      <Select.ItemText>{i.label}</Select.ItemText>
                    </Select.Item>
                  ))}
                </Select.List>
              </Select.Popup>
            </Select.Positioner>
          </Select.Portal>
        </Select.Root>
        {mark}
      </div>
    </div>
  );
}

function Check1({ id, label, checked, onChange, mark }: { id: string; label: string; checked: boolean; onChange: (b: boolean) => void; mark: React.ReactNode }) {
  return (
    <label className="check">
      <Checkbox.Root id={id} className="chat-cb" checked={checked} onCheckedChange={onChange}>
        <Checkbox.Indicator className="cb-ck"><Check size={14} strokeWidth={2} aria-hidden="true" /></Checkbox.Indicator>
      </Checkbox.Root>
      <span>{label}</span>
      {mark}
    </label>
  );
}

// the Chat test's summary (server.chat_eval): score, blockers, failures; all text, no markup
function TestResult({ j }: { j: Job }) {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const r: any = j.result || {};
  const bad = !!j.error || (r.ok === false && !r.cancelled && !r.need);
  const eval_ = r.kind === 'chat_eval';
  const blocked = eval_ && (r.blocked ? `${r.blocked} blocked${r.model ? '' : ` (${r.model_note})`}` : 'none blocked');
  return (
    <div className="test-out">
      <h3>{`Last action: ${j.name}`} <span className="soft">{bad ? 'failed' : 'finished'}</span></h3>
      {j.error && <p>{`Failed: ${j.error}`}</p>}
      {r.cancelled && <p>Cancelled: stopped before it finished; run it again any time.</p>}
      {eval_ && (
        <>
          <p><strong>Score</strong> {`${r.result}: ${r.passed} of ${r.ran} passed`}</p>
          <p className="soft small">{`${blocked}, the bar is ${r.bar} of ${r.total}${r.model ? `, model ${r.model}` : ''}${r.stopped ? ', stopped early' : ''}, notes folder ${r.manifest}`}</p>
          <p><strong>By query kind</strong> {Object.entries(r.queries).map(([k, v]) => `${k} ${v}`).join(', ')}</p>
          <p><strong>Misses</strong> {Object.entries(r.misses).map(([k, n]) => `${k.replace('_', ' ')} ${n}`).join(', ')}</p>
          <p><strong>Blockers</strong> {r.blockers.map((b: { state: string; name: string }) => `${b.state}: ${b.name}`).join(', ')}</p>
          {r.failures.length
            ? <ul>{r.failures.map((f: { id: string; question: string; why: string; answer: string }) => <li key={f.id}>{`${f.id} ${f.question}, ${f.why}. Answer: ${f.answer}`}</li>)}</ul>
            : <p>No question failed.</p>}
        </>
      )}
      {!eval_ && r.lines?.length > 0 && <pre className="out">{r.lines.join('\n')}</pre>}
    </div>
  );
}

function Body({ set }: { set: Settings }) {
  const { test } = useStore(cs);
  const [on, saved] = useSaved();
  const [at, setAt] = useState('');
  const [temp, setTemp] = useState(set.temperature);
  useEffect(() => setTemp(set.temperature), [set.temperature]);
  const change = async (key: string, body: object, id: string) => {
    if (!(await saveSetting(body))) return;
    setAt(key);
    saved(document.getElementById(id));
  };
  const mark = (k: string) => <SavedMark on={on && at === k} />;
  return (
    <>
      <Pick id="chat-length" label="Answer length" items={LENGTHS} value={set.length} onChange={(v) => change('length', { length: v }, 'chat-length')} mark={mark('length')} />
      <div className="field">
        <span id="chat-temp-l" className="lbl">Creativity</span>
        <div className="ctl" id="chat-temp">
          <Slider.Root
            className="sl"
            value={temp}
            min={0}
            max={1}
            step={0.1}
            onValueChange={(v) => setTemp(v as number)}
            onValueCommitted={(v) => change('temp', { temperature: Math.round((v as number) * 10) / 10 }, 'chat-temp')}
          >
            <Slider.Control className="sl-ctl">
              <Slider.Track className="sl-track">
                <Slider.Indicator className="sl-ind" />
                <Slider.Thumb className="sl-thumb" aria-labelledby="chat-temp-l" />
              </Slider.Track>
            </Slider.Control>
          </Slider.Root>
          {mark('temp')}
        </div>
        <p className="help">Left: sticks closely to your pages. Right: freer wording.</p>
      </div>
      <Pick id="chat-k" label="Pages read per answer" items={PASSAGES} value={set.passages} onChange={(v) => change('k', { passages: v }, 'chat-k')} mark={mark('k')} />
      <fieldset className="field">
        <legend className="lbl">Search in</legend>
        {SOURCES.map(([key, label]) => (
          <Check1 key={key} id={`chat-src-${key}`} label={label} checked={!!set.sources[key]} onChange={(b) => change('src-' + key, { sources: { [key]: b } }, `chat-src-${key}-label`)} mark={mark('src-' + key)} />
        ))}
      </fieldset>
      <div className="field">
        <Check1 id="chat-keep" label="Keep chat history" checked={set.history} onChange={(b) => change('keep', { history: b }, 'chat-keep-label')} mark={mark('keep')} />
        <p className="help">Off: new chats are forgotten when the app stops; nothing is written.</p>
      </div>
      <div className="field"><Button onClick={deleteAll}>Delete all chats</Button></div>
      <div className="field">
        <Button onClick={() => job('/api/chat/eval', {})}>Run Chat test</Button>
        <p className="help">Asks Chat 40 questions about a made-up notes folder and scores the answers. Your own notes and browsing are not used.</p>
        {test && <TestResult j={test} />}
      </div>
    </>
  );
}

export function ChatSettings() {
  const { setOpen, settings } = useStore(cs);
  if (!settings) return null;
  // like the details it replaces, the panel stays open until its button or Esc closes it: a click elsewhere, or
  // going to another section and back, does not (the open state is remembered)
  return (
    <Popover.Root
      open={setOpen}
      onOpenChange={(o, d) => {
        if (!o && (d.reason === 'outside-press' || d.reason === 'focus-out')) return;
        cs.set({ setOpen: o });
      }}
    >
      <Popover.Trigger className="btn btn-secondary" id="chat-settings">
        <Settings2 size={16} strokeWidth={1.75} aria-hidden="true" />
        Chat settings
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner className="pop-pos" side="bottom" align="end" sideOffset={8} collisionAvoidance={{ side: 'none', align: 'shift' }}>
          <Popover.Popup className="pop" aria-label="Chat settings">
            <Body set={settings} />
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}
