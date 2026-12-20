/* The pieces the Vault & Settings pages share, over the kit: a panel (a matte tile with a heading line), the busy button, links out,
   copy, code text, choices, a picker, a field, an empty line, a stopping banner and the lifecycle word. Token-only (settings.css). */
import { Select } from '@base-ui/react/select';
import { Radio } from '@base-ui/react/radio';
import { RadioGroup } from '@base-ui/react/radio-group';
import { Check, ChevronDown, CircleAlert, ExternalLink, LoaderCircle } from 'lucide-react';
import { useEffect, useRef, useState, type ButtonHTMLAttributes, type MouseEvent, type ReactNode, type Ref } from 'react';
import { Chip, Icon, Tile } from '../kit';
import State from '../kit/State';
import { announce, toast } from '../feedback';
import { t } from '../i18n';
import { show } from '../route';
import './settings.css';

/* ---- Panel: one tile per object. Its heading line holds the h2, a note and one action; rows inside split by hairlines ---- */
export function Panel({ title, note, action, id, className, boxRef, headRef, level = 2, children }: {
  title: ReactNode; note?: ReactNode; action?: ReactNode; id?: string; className?: string; boxRef?: Ref<HTMLElement>; headRef?: boolean; level?: 2 | 3; children?: ReactNode;
}) {
  const H = `h${level}` as 'h2';
  return (
    <section ref={boxRef as Ref<HTMLElement>} className={`k-tile st-panel${className ? ' ' + className : ''}`} data-tone="card" id={id} aria-labelledby={id ? `${id}-h` : undefined}>
      <div className="st-head">
        <H id={id ? `${id}-h` : undefined} tabIndex={headRef ? -1 : undefined} className="t-title">{title}</H>
        {note != null && <span className="st-note">{note}</span>}
        {action}
      </div>
      {children}
    </section>
  );
}

/* ---- Button: a 40 px pill. A click whose handler returns a promise marks it busy (aria-busy, a spinner, a second click ignored)
   until it settles. Never `disabled` for that: it would drop keyboard focus to the page. ---- */
type BtnProps = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'onClick'> & {
  variant?: 'primary' | 'secondary' | 'quiet'; onClick?: (e: MouseEvent<HTMLButtonElement>) => unknown;
};
export function Button({ variant = 'secondary', onClick, children, className, ...rest }: BtnProps) {
  const ref = useRef<HTMLButtonElement>(null);
  return (
    <button type="button" {...rest} ref={ref} className={`k-btn${className ? ' ' + className : ''}`} data-sm data-variant={variant === 'quiet' ? 'ghost' : variant}
      onClick={(e) => {
        const b = ref.current;
        if (!b || b.getAttribute('aria-busy') === 'true') return;
        const r = onClick?.(e);
        if (!r || typeof (r as Promise<unknown>).then !== 'function') return;
        b.setAttribute('aria-busy', 'true');
        const done = () => b.removeAttribute('aria-busy');
        (r as Promise<unknown>).then(done, done);
      }}>
      {children}
      <LoaderCircle className="st-busy" size={16} strokeWidth={1.8} aria-hidden="true" />
    </button>
  );
}

/** A link out: a quiet pill with the external icon (decoration; the name is the text). Only http(s) addresses are linked. */
export function ExtLink({ href, children, name }: { href?: string | null; children: ReactNode; name?: string }) {
  if (!href || !/^https?:\/\//i.test(href)) return null;
  return (
    <a className="k-btn" data-sm data-variant="ghost" href={href} target="_blank" rel="noopener noreferrer" aria-label={name}>
      {children}<ExternalLink size={14} strokeWidth={1.8} aria-hidden="true" />
    </a>
  );
}

/** A link to another page of the app: a real anchor, so a modifier opens a new tab. */
export function PageLink({ to, children, variant = 'secondary', name, after }: {
  to: string; children: ReactNode; variant?: 'primary' | 'secondary' | 'quiet'; name?: string; after?: () => void;
}) {
  return (
    <a className="k-btn" data-sm data-variant={variant === 'quiet' ? 'ghost' : variant} href={`#${to}`} aria-label={name} onClick={(e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
      e.preventDefault();
      after?.();
      show(to, true);
    }}>{children}</a>
  );
}

/** Copy: the label turns to a check and "Copied" for 1.5 s (announced). A failure runs `fail` or toasts it. */
export function CopyButton({ text, label = t('Copy'), variant = 'secondary', fail = t('Copy failed.'), onDone }: {
  text: () => string | Promise<string>; label?: string; variant?: 'primary' | 'secondary' | 'quiet'; fail?: string | (() => void); onDone?: () => void;
}) {
  const [done, setDone] = useState(false);
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  return (
    <Button variant={variant}
      onClick={() => Promise.resolve().then(text).then((s) => navigator.clipboard.writeText(s)).then(
        () => { announce(t('Copied')); onDone?.(); setDone(true); clearTimeout(timer.current); timer.current = window.setTimeout(() => setDone(false), 1500); },
        () => (typeof fail === 'function' ? fail() : toast.error(fail)),
      )}>
      {done ? <><Check size={16} strokeWidth={1.8} aria-hidden="true" />{t('Copied')}</> : label}
    </Button>
  );
}

/** Code text the user copies (a command, a path, a snippet): a quiet well, the code face, Copy at the top right. Never translated. */
export function Pre({ text, fail = t('Copy failed; select the text and copy it.') }: { text: string; fail?: string }) {
  return (
    <div className="st-code">
      <pre data-user-content>{text}</pre>
      <div className="st-code-copy"><CopyButton text={() => text} fail={fail} /></div>
    </div>
  );
}

/* ---- Choices: chips. kind="one": a radio group (arrows choose); kind="many": toggle buttons with aria-pressed ---- */
type Option = { value: string; label: ReactNode; disabled?: boolean; id?: string };
type ChoiceProps = { label: string; options: Option[]; id?: string } & (
  | { kind: 'one'; value: string; onChange: (value: string) => void }
  | { kind: 'many'; value: string[]; onToggle: (value: string, pressed: boolean) => void }
);
export function Choices(p: ChoiceProps) {
  if (p.kind === 'one') {
    return (
      <RadioGroup id={p.id} className="st-chips" aria-label={p.label} value={p.value} onValueChange={(v) => p.onChange(v as string)}>
        {p.options.map((o) => <Radio.Root key={o.value} value={o.value} disabled={o.disabled} className="k-chip st-choice" data-sound="tap">{o.label}</Radio.Root>)}
      </RadioGroup>
    );
  }
  return (
    <div id={p.id} className="st-chips" role="group" aria-label={p.label}>
      {p.options.map((o) => {
        const on = p.value.includes(o.value);
        return <Chip key={o.value} id={o.id} selected={on} disabled={o.disabled} onClick={() => p.onToggle(o.value, !on)}>{o.label}</Chip>;
      })}
    </div>
  );
}

/* ---- Pick: one Select; `groups` have a label (a runner) or none. The id goes on the trigger, which says `name` ---- */
export type Opt = { value: string; label: string; soft?: boolean; lang?: string };
export function Pick({ id, name, value, onChange, groups }: { id: string; name: string; value: string; onChange: (v: string) => void; groups: { label?: string; items: Opt[] }[] }) {
  const flat = groups.flatMap((g) => g.items);
  const item = (o: Opt) => (
    <Select.Item key={o.value} value={o.value} className="st-item" data-opt={o.value} lang={o.lang}>
      <Select.ItemIndicator className="st-item-check"><Check size={14} strokeWidth={2} aria-hidden="true" /></Select.ItemIndicator>
      <Select.ItemText lang={o.lang}>{o.label}</Select.ItemText>
    </Select.Item>
  );
  return (
    <Select.Root value={value} items={flat.map((o) => ({ value: o.value, label: o.label }))} onValueChange={(v) => onChange(v as string)}>
      <Select.Trigger id={id} className="st-select" aria-label={name}>
        <Select.Value />
        <Select.Icon><ChevronDown size={16} strokeWidth={1.8} aria-hidden="true" /></Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Positioner className="st-pos" sideOffset={4} alignItemWithTrigger={false}>
          <Select.Popup className="st-popup">
            <Select.List>
              {groups.map((g, i) => (g.label ? (
                <Select.Group key={g.label}>
                  <Select.GroupLabel className="st-group">{g.label}</Select.GroupLabel>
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

/** A labelled field with its help line: the label is visible, the control is the child. */
export function Field({ id, label, help, children }: { id: string; label: string; help?: ReactNode; children: ReactNode }) {
  return (
    <div className="st-field">
      <label htmlFor={id}>{label}</label>
      <div className="st-field-row">{children}</div>
      {help && <p className="help" id={`${id}-help`}>{help}</p>}
    </div>
  );
}

/** A problem glyph for a line that says what went wrong. */
export const Alert = ({ size = 16 }: { size?: number }) => <Icon icon={CircleAlert} size={size} className="st-alert" />;

/** A filled "done" mark. */
export const Filled = ({ size = 14 }: { size?: number }) => (
  <svg className="glyph" width={size} height={size} viewBox="0 0 12 12" aria-hidden="true" focusable="false">
    <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
    <circle cx="6" cy="6" r="2.8" fill="currentColor" />
  </svg>
);

/** An empty list's line: what this is and, in the same line, the one action that fills it. */
export function Empty({ kind, children, action }: { kind: 'first' | 'none' | 'cleared'; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="st-empty" data-kind={kind}>
      <p>{children}</p>
      {action}
    </div>
  );
}

/** An error that stops a page: what happened, what did not change, then one-tap recovery. It speaks once (role alert). */
export function Banner({ title, children, actions, id }: { title: string; children: ReactNode; actions: ReactNode; id?: string }) {
  return (
    <Tile as="section" className="st-banner" id={id} role="alert">
      <Alert size={22} />
      <div>
        <h2 className="t-title">{title}</h2>
        <p>{children}</p>
      </div>
      <div className="st-banner-acts">{actions}</div>
    </Tile>
  );
}

export type Life = 'queued' | 'searchable' | 'forming' | 'done' | 'delayed' | 'failed';
const LIFE: Record<Life, ['ok' | 'warn' | 'off' | 'bad', string]> = {
  queued: ['off', t('Queued')], searchable: ['ok', t('Searchable now')], forming: ['warn', t('Forming')],
  done: ['ok', t('Done')], delayed: ['warn', t('Delayed')], failed: ['bad', t('Failed')],
};
export const LifeChip = ({ k }: { k: Life }) => <span className="st-life" data-life={k}><State s={LIFE[k][0]} word={LIFE[k][1]} /></span>;

/** What moved just now: one line led by an ember dot (the one lit thing of a page). The dot is decoration; the line carries the meaning. */
export function Lit({ children }: { children: ReactNode }) {
  return <p className="st-lit"><span className="st-dot" aria-hidden="true" /><span>{children}</span></p>;
}

/** The words of a stepper that cross-fade when they change. */
export function StepText({ label, current }: { label: string; current?: boolean }) {
  const was = useRef(label); // the first words show at once; every later words fade in (the key remounts the span, which replays it)
  const faded = useRef(false); // sticky: a re-render with the same words must not drop the class and cut the fade short
  if (was.current !== label) { was.current = label; faded.current = true; }
  return <span key={label} className={'st-steptext' + (faded.current ? ' st-in-fade' : '')} aria-current={current ? 'step' : undefined}>{label}</span>;
}

/** Stepped progress: a track cut into `total` segments, the first `done` filled. role=progressbar, its words are the valuetext. */
export function Steps({ done, total, label, name, id, text = true }: { done: number; total: number; label: string; name: string; id?: string; text?: boolean }) {
  return (
    <div className="st-steps">
      <div id={id} className="st-track" role="progressbar" aria-label={name} aria-valuemin={0} aria-valuemax={total} aria-valuenow={done} aria-valuetext={label}>
        {Array.from({ length: total }, (_, i) => <span key={i} className="st-seg" data-done={i < done ? '' : undefined} />)}
      </div>
      {text && <StepText label={label} />}
    </div>
  );
}
