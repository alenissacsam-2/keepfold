/* SettingsRow: the one row for every "what it is / what it says / what you can do" board: Status, What
   AI apps were told, Dashboard and notes folder, and waves 3c and 3d. Use it inside <Board>.

   Grid: [state 96 px] label + detail (1fr) [value] [actions]. Under 720 px it stacks: state, label,
   value, detail, actions, all left-aligned. At least 48 px high, a crease rule above each row.

   Props (only `label` is required):
     label    the row's name
     detail   a line under it (15 px, ink-soft, 60ch). With `check` it also describes the checkbox
              (aria-describedby), so the reason a checkbox is disabled is read with it
     value    text on the right, tabular; wrap it in <span className="srow-big"> for 21.5 px
     time     the exact time of `value`: kept as the title attribute and also shown in a Tooltip on
              keyboard focus after 500 ms (hover-only text fails keyboard users)
     state    a <State/> cell; pass it on every row of a board that has states
     actions  buttons; at most one variant="primary" per board, the one that fixes the row's problem
     check    { checked, onChange(next), disabled? }: a Base UI Checkbox row whose label is its text.
              onChange may return a promise; once it settles (and did not give false) the Saved mark
              shows beside the label for 1.5 s and is announced. false puts the box back.
              id: DOM id of the checkbox. quiet: no Saved mark, for a box that only chooses (Connect's
              app boxes are saved by Apply, Browsing's form boxes by the board's Save, not by the click).
     id       DOM id of the row (tests, links) */
import { Checkbox } from '@base-ui/react/checkbox';
import { Tooltip } from '@base-ui/react/tooltip';
import { Check } from 'lucide-react';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { SavedMark, useSaved } from './feedback';

export type SettingsRowProps = {
  label: ReactNode;
  detail?: ReactNode;
  value?: ReactNode;
  time?: string;
  state?: ReactNode;
  actions?: ReactNode;
  check?: { checked: boolean; onChange: (next: boolean) => unknown; disabled?: boolean; id?: string; quiet?: boolean };
  id?: string;
};

function Value({ value, time }: { value: ReactNode; time?: string }) {
  const [tip, setTip] = useState(false);
  const t = useRef(0);
  useEffect(() => () => clearTimeout(t.current), []);
  if (!time) return <span className="srow-val">{value}</span>;
  // controlled: the native title covers the pointer, this tooltip is the keyboard's
  return (
    <Tooltip.Root open={tip} onOpenChange={() => {}}>
      <Tooltip.Trigger
        render={
          <span
            className="srow-val srow-time"
            tabIndex={0}
            title={time}
            onFocus={(e) => {
              if (e.currentTarget.matches(':focus-visible')) t.current = window.setTimeout(() => setTip(true), 500);
            }}
            onBlur={() => {
              clearTimeout(t.current);
              setTip(false);
            }}
          />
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

export default function SettingsRow({ id, state, label, detail, value, time, actions, check }: SettingsRowProps) {
  const uid = useId();
  const [saved, save] = useSaved();
  const text = useRef<HTMLSpanElement>(null);
  const [on, setOn] = useState(check?.checked ?? false);
  useEffect(() => setOn(check?.checked ?? false), [check?.checked]);
  const head = check ? (
    <label className="srow-label srow-check">
      <Checkbox.Root
        className="cb"
        id={check.id}
        checked={on}
        disabled={check.disabled}
        aria-labelledby={`${uid}-l`}
        aria-describedby={detail ? `${uid}-d` : undefined}
        onCheckedChange={async (next) => {
          setOn(next);
          if ((await check.onChange(next)) === false) setOn(!next);
          else if (!check.quiet) save(text.current);
        }}
      >
        <Checkbox.Indicator className="cb-i">
          <Check size={14} strokeWidth={2.5} aria-hidden="true" />
        </Checkbox.Indicator>
      </Checkbox.Root>
      <span id={`${uid}-l`} ref={text}>{label}</span>
      <SavedMark on={saved} />
    </label>
  ) : (
    <span className="srow-label">{label}</span>
  );
  return (
    <div className="srow" id={id} data-has-state={state ? '' : undefined}>
      {state && <div className="srow-state">{state}</div>}
      <div className="srow-head">{head}</div>
      {value != null && value !== '' && <div className="srow-v"><Value value={value} time={time} /></div>}
      {detail && <div className="srow-detail" id={`${uid}-d`}>{detail}</div>}
      {actions && <div className="srow-acts">{actions}</div>}
    </div>
  );
}
