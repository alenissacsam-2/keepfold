/* The app's command palette: a Base UI Dialog around a plain combobox and listbox (ARIA 1.2: the input keeps focus, aria-activedescendant
   names the active option). No cmdk here: its bundled Radix dialog carries a style-element injector the app's CSP must never see.
   Ctrl+K (Cmd+K) toggles it. It acts: rows are actions from the registry (palette.ts) grouped by verb, recents first on an empty
   query, and an "Ask" row on any text. Keyboard first: a key (or reduced motion) only fades it, 160 ms, with no movement. A pointer on a control (the sidebar's
   search pill) opens it out of that control and closes it back into it (morph.ts: transform only, a spring that squishes a little, the contents fade in late);
   with no control to grow from it scales .98 to 1. Results never animate while typing. The selected row's pill glides between rows (layoutId, spring `lens`) for a pointer, and jumps for a key or reduced motion. */
import { Dialog } from '@base-ui/react/dialog';
import { Search } from 'lucide-react';
import * as m from 'motion/react-m';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { actions, closePalette, openPalette, paletteUi, recents, registryVersion, remember, headText, type PaletteAction } from './palette';
import { Input } from './kit';
import { t } from './i18n';
import { morphClose, morphOpen } from './morph';
import { SPRING, canMove } from './motion';
import { show } from './route';
import { useStore } from './store';
import { where } from './shell/nav';
import './palette.css';

type Row = { value: string; title: string; run: () => void };
type Group = { heading: string; rows: Row[] };
const ASK = 'ask';

function build(q: string, list: PaletteAction[]): Group[] {
  const needle = q.toLowerCase();
  const hit = (a: PaletteAction) => !needle || (a.title + ' ' + (a.keywords ?? '') + ' ' + a.verb).toLowerCase().includes(needle);
  const out: Group[] = [];
  const row = (a: PaletteAction, value = a.id): Row => ({ value, title: a.title, run: a.run });
  if (!needle) {
    const r = recents().map((id) => list.find((a) => a.id === id)).filter((a): a is PaletteAction => !!a);
    if (r.length) out.push({ heading: 'Recent', rows: r.map((a) => row(a, 'recent:' + a.id)) });
  }
  const verbs: string[] = [];
  for (const a of list) if (!verbs.includes(a.verb)) verbs.push(a.verb);
  for (const v of verbs) {
    const mine = list.filter((a) => a.verb === v && hit(a));
    if (mine.length) out.push({ heading: v, rows: mine.map((a) => row(a)) });
  }
  if (q) out.push({ heading: 'Ask', rows: [{ value: ASK, title: t('Ask Chat: {q}', { q }), run: () => show('chat', true) }] });
  return out;
}

export function PaletteButton({ className }: { className?: string }) {
  return (
    <button type="button" className={className} aria-label={t('Search and actions')} aria-haspopup="dialog" onClick={openPalette}>
      <Search size={20} strokeWidth={1.75} aria-hidden="true" />
    </button>
  );
}

export default function AppPalette() {
  const { open, from } = useStore(paletteUi);
  useStore(registryVersion);
  const [q, setQ] = useState('');
  const [sel, setSel] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLDivElement | null>(null);
  const asker = useRef(from); // the control that asked, read when the box mounts and when it closes
  asker.current = from;
  const mounted = useCallback((el: HTMLDivElement | null) => { box.current = el; if (el) morphOpen(el, asker.current); }, []);
  useLayoutEffect(() => { if (!open && box.current) morphClose(box.current, asker.current); }, [open]);
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if (where.get().g !== 'app') return; // the dashboard group has its own palette on the same chord
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (paletteUi.get().open) closePalette();
        else openPalette();
      }
    };
    addEventListener('keydown', f);
    return () => removeEventListener('keydown', f);
  }, []);
  const seen = useRef<Group[]>([]); // the rows as they were when it closed: the box keeps its shape while it leaves
  const groups = useMemo(() => (open ? (seen.current = build(q.trim(), actions())) : seen.current), [open, q]);
  const flat = groups.flatMap((g) => g.rows);
  const at = Math.max(0, Math.min(sel, flat.length - 1));
  useEffect(() => {
    document.getElementById('apal-opt-' + at)?.scrollIntoView({ block: 'nearest' });
  }, [at, open]);
  const run = (r: Row | undefined) => {
    if (!r) return;
    if (r.value !== ASK) remember(r.value.replace(/^recent:/, ''));
    closePalette();
    r.run();
  };
  let n = -1;
  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && closePalette()} onOpenChangeComplete={(o) => { if (!o) { setQ(''); setSel(0); } }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="scrim apal-scrim" />
        <Dialog.Popup ref={mounted} id="palette" className="apal" aria-modal="true" initialFocus={() => input.current}
          onKeyDown={(e) => { if (e.key === 'Tab') { e.preventDefault(); input.current?.focus(); } }}>
          <Dialog.Title className="visually-hidden">{t('Search and actions')}</Dialog.Title>
          <Input
            ref={input} look="line" className="apal-input" role="combobox" aria-expanded="true" aria-controls="apal-list" aria-autocomplete="list"
            aria-activedescendant={flat.length ? 'apal-opt-' + at : undefined} placeholder={t('Search or run an action')} aria-label={t('Search or run an action')}
            value={q} onChange={(e) => { setQ(e.target.value); setSel(0); }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return;
              if (e.key === 'ArrowDown') { e.preventDefault(); setSel(Math.min(at + 1, flat.length - 1)); }
              else if (e.key === 'ArrowUp') { e.preventDefault(); setSel(Math.max(at - 1, 0)); }
              else if (e.key === 'Home') { e.preventDefault(); setSel(0); }
              else if (e.key === 'End') { e.preventDefault(); setSel(flat.length - 1); }
              else if (e.key === 'Enter') { e.preventDefault(); run(flat[at]); }
            }}
          />
          <m.div layoutScroll id="apal-list" className="apal-list" role="listbox" aria-label={t('Actions')}>
            {groups.map((g) => (
              <div key={g.heading} className="apal-group" role="group" aria-label={headText(g.heading)}>
                <p className="apal-head" aria-hidden="true">{headText(g.heading)}</p>
                {g.rows.map((r) => {
                  const i = ++n;
                  return (
                    <div key={r.value} id={'apal-opt-' + i} role="option" aria-selected={i === at} className="apal-row" data-selected={i === at}
                      onMouseMove={() => i !== at && setSel(i)} onClick={() => run(r)}>
                      {i === at && <m.span layoutId={'apal-sel-' + q} className="apal-pill" aria-hidden="true" transition={canMove() ? SPRING.lens : { duration: 0 }} />}
                      <span className="apal-t">{r.title}</span>
                    </div>
                  );
                })}
              </div>
            ))}
          </m.div>
          {q.trim() && !flat.length && <p className="apal-empty" role="status">{t('Nothing matches. Try fewer words.')}</p>}
          <p className="apal-foot">{t('Enter runs, arrows move, Esc closes.')}</p>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
