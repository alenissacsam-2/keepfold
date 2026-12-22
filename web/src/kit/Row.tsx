/* Row: the one line of a settings page: [state] label + detail, value and actions on the right. Props (only `label` is required):
     label    the row's name (a node; with `check` it is the checkbox's label)
     detail   a line under it; with `check` it also describes the checkbox (aria-describedby)
     value    text on the right, tabular
     time     the exact time of `value`: the title attribute, and a Tooltip on keyboard focus after 500 ms
     state    a <State/> shown before the label
     actions  buttons (at most one primary per panel)
     check    { checked, onChange(next), disabled?, id?, quiet?, switch? }: a checkbox row. onChange may return a promise; once it settles
              without false the Saved mark shows for 1.5 s. false puts the box back. quiet: no Saved mark.
              switch: a setting that applies at once draws a Switch at the right, not a checkbox (a batch applied later keeps the checkbox).
     id       DOM id of the row */
import { Checkbox } from '@base-ui/react/checkbox';
import { Tooltip } from '@base-ui/react/tooltip';
import { Check } from 'lucide-react';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { SavedMark, useSaved } from '../feedback';
import Switch from './Switch';
import './row.css';

export type RowProps = {
  label: ReactNode; detail?: ReactNode; value?: ReactNode; time?: string; state?: ReactNode; actions?: ReactNode; id?: string;
  check?: { checked: boolean; onChange: (next: boolean) => unknown; disabled?: boolean; id?: string; quiet?: boolean; switch?: boolean };
};

/** The checkbox every page uses: a squircle box that fills with ink. */
export function Box({ id, checked, disabled, onChange, ...aria }: { id?: string; checked: boolean; disabled?: boolean; onChange: (next: boolean) => void; 'aria-labelledby'?: string; 'aria-describedby'?: string; 'aria-label'?: string }) {
  return (
    <Checkbox.Root className="k-box" id={id} checked={checked} disabled={disabled} onCheckedChange={onChange} {...aria}>
      <Checkbox.Indicator className="k-box-i"><Check size={14} strokeWidth={2.5} aria-hidden="true" /></Checkbox.Indicator>
    </Checkbox.Root>
  );
}

function Value({ value, time }: { value: ReactNode; time?: string }) {
  const [tip, setTip] = useState(false);
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  if (!time) return <span className="kr-val">{value}</span>;
  // controlled: the native title covers the pointer, this tooltip is the keyboard's
  return (
    <Tooltip.Root open={tip} onOpenChange={() => {}}>
      <Tooltip.Trigger
        render={
          <span className="kr-val kr-time" tabIndex={0} title={time}
            onFocus={(e) => { if (e.currentTarget.matches(':focus-visible')) timer.current = window.setTimeout(() => setTip(true), 500); }}
            onBlur={() => { clearTimeout(timer.current); setTip(false); }} />
        }
      >
        {value}
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-pos" side="top" sideOffset={6}>
          <Tooltip.Popup className="tip">{time}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

export default function Row({ id, state, label, detail, value, time, actions, check }: RowProps) {
  const uid = useId();
  const [saved, save] = useSaved();
  const text = useRef<HTMLSpanElement>(null);
  const [on, setOn] = useState(check?.checked ?? false);
  useEffect(() => setOn(check?.checked ?? false), [check?.checked]);
  const flip = async (next: boolean) => {
    setOn(next);
    if ((await check!.onChange(next)) === false) setOn(!next);
    else if (!check!.quiet) save(text.current);
  };
  const aria = { 'aria-labelledby': `${uid}-l`, 'aria-describedby': detail ? `${uid}-d` : undefined };
  const asSwitch = !!check?.switch;
  const swId = check?.id ?? `${uid}-sw`;
  const head = check && !asSwitch ? (
    <label className="kr-label kr-check">
      <Box id={check.id} checked={on} disabled={check.disabled} {...aria} onChange={flip} />
      <span id={`${uid}-l`} ref={text}>{label}</span>
      <SavedMark on={saved} />
    </label>
  ) : asSwitch ? (
    <label className="kr-label kr-check" htmlFor={swId}><span id={`${uid}-l`} ref={text}>{label}</span><SavedMark on={saved} /></label>
  ) : <span className="kr-label">{label}</span>;
  const hasValue = value != null && value !== '';
  return (
    <div className="kr-row" id={id} data-has-state={state ? '' : undefined}>
      <div className="kr-head">{state && <span className="kr-state">{state}</span>}{head}</div>
      {detail && <div className="kr-detail" id={`${uid}-d`}>{detail}</div>}
      {(hasValue || actions || asSwitch) && (
        <div className="kr-side">
          {asSwitch && <Switch id={swId} checked={on} disabled={check!.disabled} {...aria} onChange={flip} />}
          {hasValue && <span className="kr-v"><Value value={value} time={time} /></span>}
          {actions && <div className="kr-acts">{actions}</div>}
        </div>
      )}
    </div>
  );
}
