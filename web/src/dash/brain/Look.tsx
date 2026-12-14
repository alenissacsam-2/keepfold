import { Popover } from '@base-ui/react/popover';
import { Toolbar } from '@base-ui/react/toolbar';
import { useCallback, useId } from 'react';
import Button from '../../Button';
import { useStore } from '../../store';
import { t } from '../../i18n';
import { useLayer } from '../layers';
import { bs, closeLook, engine, look, setStyle } from './host';

/* eslint-disable @typescript-eslint/no-explicit-any */
// Look: the brain's style, generated from the engine's STYLE_SCHEMA and PRESETS (a range, a checkbox
// or a select for each key). There is no Look button when the engine lacks the schema.
const same = (a: unknown, b: unknown) => (typeof a === 'number' && typeof b === 'number' ? Math.abs(a - b) < 1e-6 : a === b);
const fmtVal = (f: any, v: number) => {
  const dec = String(f.step || 1).split('.')[1];
  return String(+(+v).toFixed(dec ? dec.length : 0));
};

function Row({ f, style }: { f: any; style: Record<string, any> }) {
  const id = useId(), help = f.help ? `${id}-h` : undefined, v = style[f.key];
  if (f.type === 'toggle') {
    return (
      <div className="look-row">
        <label className="look-check">
          <input type="checkbox" aria-describedby={help} checked={!!v} onChange={(e) => setStyle({ [f.key]: e.target.checked })} />
          {f.label}
        </label>
        {f.help && <p className="look-help" id={help}>{f.help}</p>}
      </div>
    );
  }
  if (f.type === 'range') {
    const shown = v != null ? fmtVal(f, v) : '';
    return (
      <div className="look-row">
        <label className="look-label" htmlFor={id}>{f.label}</label>
        <div className="look-range">
          <input id={id} type="range" min={f.min} max={f.max} step={f.step || 'any'} value={v ?? f.min} aria-describedby={help} aria-valuetext={shown}
            onChange={(e) => setStyle({ [f.key]: +e.target.value })} />
          <output htmlFor={id} className="tabular">{shown}</output>
        </div>
        {f.help && <p className="look-help" id={help}>{f.help}</p>}
      </div>
    );
  }
  if (f.type === 'choice') {
    const opts: [any, string][] = f.options || [];
    const at = opts.findIndex(([o]) => same(o, v));
    return (
      <div className="look-row">
        <label className="look-label" htmlFor={id}>{f.label}</label>
        <select id={id} className="look-select" aria-describedby={help} value={at < 0 ? '' : String(at)} onChange={(e) => setStyle({ [f.key]: opts[+e.target.value][0] })}>
          {at < 0 && <option value="" disabled>{t('Custom')}</option>}
          {opts.map(([, word], i) => <option key={i} value={String(i)}>{word}</option>)}
        </select>
        {f.help && <p className="look-help" id={help}>{f.help}</p>}
      </div>
    );
  }
  return null;
}

/** The Look button, and the popover it opens. Esc closes it through the shell's escape stack. */
export default function LookButton() {
  const { open } = useStore(look);
  const { style } = useStore(bs);
  const close = useCallback(() => closeLook(), []);
  useLayer(open, close);
  const CB = engine(), schema: any[] = CB?.STYLE_SCHEMA || [], presets: any[] = CB?.PRESETS || [];
  const full = (p: any) => Object.assign({}, CB.DEFAULT_STYLE, p.style);
  const cur = presets.findIndex((p) => schema.every((f) => same(style[f.key], full(p)[f.key])));
  const groups: string[] = [];
  for (const f of schema) if (!groups.includes(f.group)) groups.push(f.group);
  const pid = useId();
  return (
    <Popover.Root open={open} onOpenChange={(o, d) => { if (o) look.set({ open: true, from: document.activeElement as HTMLElement }); else if (d.reason !== 'escape-key') closeLook(); }}>
      <Toolbar.Button render={<Popover.Trigger />} className="tb-btn" aria-keyshortcuts="L" title={t('Change how the brain looks (L in the brain)')}>{t('Look')}</Toolbar.Button>
      <Popover.Portal>
        <Popover.Positioner className="look-pos" side="bottom" align="end" sideOffset={8} collisionPadding={8}>
          <Popover.Popup className="look" finalFocus={() => { const f = look.get().from; return f && f.isConnected ? f : true; }}>
            <Popover.Title className="look-title">{t('Look')}</Popover.Title>
            <div className="look-row">
              <label className="look-label" htmlFor={pid}>{t('Presets')}</label>
              <select id={pid} className="look-select" value={cur < 0 ? '' : String(cur)} onChange={(e) => setStyle(full(presets[+e.target.value]))}>
                {cur < 0 && <option value="" disabled>{t('Custom')}</option>}
                {presets.map((p, i) => <option key={p.id ?? i} value={String(i)}>{p.label}</option>)}
              </select>
            </div>
            {groups.map((g) => (
              <fieldset className="look-group" key={g}>
                <legend>{g}</legend>
                {schema.filter((f) => f.group === g).map((f) => <Row key={f.key} f={f} style={style} />)}
              </fieldset>
            ))}
            <Button variant="quiet" onClick={() => setStyle(Object.assign({}, CB.DEFAULT_STYLE))}>{t('Reset')}</Button>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}
