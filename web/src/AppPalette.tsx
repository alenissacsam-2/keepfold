/* The app's command palette: cmdk's `Command` (never `Command.Dialog`, whose Radix Dialog injects a style element) inside a Base UI
   Dialog, as the dashboard's palette is. cmdk only lists and selects; filtering is ours. Ctrl+K (Cmd+K) toggles it. It acts: rows
   are actions from the registry (palette.ts) grouped by verb, recents first on an empty query, and an "Ask" row on any text.
   Keyboard first: opened or closed by a key it has no motion at all; opened by a pointer the backdrop dims (80 ms) and the palette
   scales .98 to 1 (160 ms). Results never animate while typing. */
import { Dialog } from '@base-ui/react/dialog';
import { Command } from 'cmdk';
import { Search } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { actions, closePalette, openPalette, paletteUi, recents, registryVersion, remember, type PaletteAction } from './palette';
import { show } from './route';
import { useStore } from './store';
import './palette.css';

type Row = { value: string; title: string; run: () => void };
type Group = { heading: string; rows: Row[] };
const ASK = 'ask';

function build(q: string, list: PaletteAction[]): Group[] {
  const needle = q.toLowerCase();
  const hit = (a: PaletteAction) => !needle || (a.title + ' ' + (a.keywords ?? '') + ' ' + a.verb).toLowerCase().includes(needle);
  const out: Group[] = [];
  const rows = (a: PaletteAction): Row => ({ value: a.id, title: a.title, run: a.run });
  if (!needle) {
    const r = recents().map((id) => list.find((a) => a.id === id)).filter((a): a is PaletteAction => !!a);
    if (r.length) out.push({ heading: 'Recent', rows: r.map(rows) });
  }
  const verbs: string[] = [];
  for (const a of list) if (!verbs.includes(a.verb)) verbs.push(a.verb);
  for (const v of verbs) {
    const mine = list.filter((a) => a.verb === v && hit(a));
    if (mine.length) out.push({ heading: v, rows: mine.map((a) => ({ ...rows(a), value: v + ':' + a.id })) });
  }
  if (q) out.push({ heading: 'Ask', rows: [{ value: ASK, title: `Ask Chat: ${q}`, run: () => show('chat', true) }] });
  return out;
}

export function PaletteButton({ className }: { className?: string }) {
  return (
    <button type="button" className={className} aria-label="Search and actions" aria-haspopup="dialog" onClick={openPalette}>
      <Search size={20} strokeWidth={1.75} aria-hidden="true" />
    </button>
  );
}

export default function AppPalette() {
  const { open } = useStore(paletteUi);
  useStore(registryVersion);
  const [q, setQ] = useState('');
  const [sel, setSel] = useState('');
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (paletteUi.get().open) closePalette();
        else openPalette();
      }
    };
    addEventListener('keydown', f);
    return () => removeEventListener('keydown', f);
  }, []);
  useEffect(() => {
    if (!open) {
      setQ('');
      setSel('');
    }
  }, [open]);
  const groups = useMemo(() => (open ? build(q.trim(), actions()) : []), [open, q]);
  const flat = groups.flatMap((g) => g.rows);
  const current = flat.some((r) => r.value === sel) ? sel : flat[0]?.value ?? '';
  const run = (r: Row | undefined) => {
    if (!r) return;
    if (r.value !== ASK) remember(r.value.includes(':') ? r.value.split(':').slice(1).join(':') : r.value);
    closePalette();
    r.run();
  };
  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && closePalette()}>
      <Dialog.Portal>
        <Dialog.Backdrop className="scrim apal-scrim" />
        <Dialog.Popup id="palette" className="apal" aria-modal="true" initialFocus={() => input.current}
          onKeyDown={(e) => { if (e.key === 'Tab') { e.preventDefault(); input.current?.focus(); } }}>
          <Dialog.Title className="visually-hidden">Search and actions</Dialog.Title>
          <Command shouldFilter={false} loop={false} vimBindings={false} value={current} onValueChange={setSel}>
            <Command.Input ref={input} className="apal-input" placeholder="Search or run an action" aria-label="Search or run an action" value={q} onValueChange={setQ}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) run(flat.find((r) => r.value === current)); }} />
            <Command.List className="apal-list">
              {groups.map((g) => (
                <Command.Group key={g.heading} heading={g.heading} className="apal-group">
                  {g.rows.map((r) => (
                    <Command.Item key={g.heading + r.value} value={r.value} className="apal-row" onSelect={() => run(r)}>{r.title}</Command.Item>
                  ))}
                </Command.Group>
              ))}
            </Command.List>
            {q.trim() && !flat.length && <p className="apal-empty" role="status">Nothing matches. Try fewer words.</p>}
          </Command>
          <p className="apal-foot">Enter runs, arrows move, Esc closes.</p>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
