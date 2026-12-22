import { Dialog } from '@base-ui/react/dialog';
import { Command } from 'cmdk';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { setRecall } from '../eyes';
import { t } from '../i18n';
import { useStore } from '../store';
import { copyText } from './copy';
import { closePalette, palette } from './layers';
import { show } from './route';
import { ITEMS, hrefOf } from '../shell/nav';
import { LIVE } from './mode';
import { TITLES, type Section } from './sections';
import { commandRows, kindWord, search, snippet } from './search';
import { readerBus } from './reader/bus';
import { dash, type Home } from './store';

// The command palette (X5): cmdk's `Command` (never `Command.Dialog`, whose Radix Dialog injects a
// style element through RemoveScroll) inside a Base UI Dialog. cmdk only lists and selects: filtering is
// ours (shouldFilter false), because the Pages group is a page search with its own ranking.
// No open or close motion: nothing here has a transition or an animation.
type Row = { value: string; title: string; sub?: string; right: ReactNode; run: () => void; page?: true };
type Group = { heading: string; rows: Row[] };
const APP_PLACES = (['chat', 'review', 'tonight', 'settings'] as const).map((id) => ITEMS[id]);

function build(home: Home, q: string, sections: Section[]): Group[] {
  const needle = q.toLowerCase();
  const out: Group[] = [];
  const secs = sections.filter((s) => !needle || TITLES[s].toLowerCase().includes(needle) || s.includes(needle));
  // the app's places (Chat, Needs you, Wrap-up, Vault & Settings) are pages of /manage, so a live dashboard links to them; a snapshot has no app
  const apps = LIVE ? APP_PLACES.filter((it) => !needle || it.label.toLowerCase().includes(needle) || it.id.includes(needle)) : [];
  const rows: Row[] = [
    ...secs.map((s) => ({ value: 'sec:' + s, title: TITLES[s], right: t('Key {n}', { n: String(sections.indexOf(s) + 1) }), run: () => show(s) })),
    ...apps.map((it) => ({ value: 'app:' + it.id, title: it.label, right: '', run: () => location.assign(hrefOf(it, 'dash')) })),
  ];
  if (rows.length) out.push({ heading: t('Sections'), rows });
  if (!needle) return out; // an empty query shows only the sections
  const cmds = commandRows(home).filter((c) => c.cmd.toLowerCase().includes(needle) || c.desc.toLowerCase().includes(needle)).slice(0, 6);
  if (cmds.length) {
    out.push({ heading: t('Commands'), rows: cmds.map((c) => ({ value: 'cmd:' + c.cmd, title: c.cmd, sub: c.desc, right: t('Copy'), run: () => void copyText(c.cmd) })) });
  }
  const lobes = new Map((home.clusters ?? []).map((c) => [c.id, c.title]));
  const hits = search(home, needle).slice(0, 40);
  if (hits.length) {
    out.push({
      heading: t('Pages'),
      rows: hits.map((x) => {
        const p = x.h.p, lobe = p.cluster ? lobes.get(p.cluster) : undefined;
        return {
          value: 'page:' + p.id, page: true, title: String(p.title ?? p.id), sub: String(p.summary || snippet(x)), run: () => readerBus.open(p.id, palette.get().from),
          right: (<><span className="pal-kind">{kindWord(String(p.kind))}</span>{lobe && <span className="pal-chip">{lobe}</span>}</>),
        };
      }),
    });
  }
  return out;
}

// the result groups, one row each; picking a row (Enter or click) runs it
function ResultList({ groups, go }: { groups: ReturnType<typeof build>; go: (r: Row) => void }) {
  return (
    <Command.List className="pal-list">
      {groups.map((g) => (
        <Command.Group key={g.heading} heading={g.heading} className="pal-group">
          {g.rows.map((r) => (
            <Command.Item key={r.value} value={r.value} className="pal-row" onSelect={() => go(r)}>
              <span className="pal-ttl">{r.title}</span>
              <span className="pal-right">{r.right}</span>
              {r.sub && <span className="pal-sub" data-user-content>{r.sub}</span>}
            </Command.Item>
          ))}
        </Command.Group>
      ))}
    </Command.List>
  );
}

export default function Palette({ sections }: { sections: Section[] }) {
  const { open, q: saved, from } = useStore(palette);
  const home = useStore(dash).home;
  const [text, setText] = useState(saved);
  const [q, setQ] = useState(saved); // the debounced query the results follow
  const [sel, setSel] = useState(0);
  const timer = useRef(0);
  const toReader = useRef(false); // a page was chosen: the reader takes focus, so the palette gives none back
  const input = useRef<HTMLInputElement>(null);

  const groups = useMemo(() => (home ? build(home, q.trim(), sections) : []), [home, q, sections]);
  const rows = groups.flatMap((g) => g.rows);
  const at = Math.max(0, Math.min(sel, rows.length - 1)); // a live update can shorten the list: the index is clamped
  const trimmed = q.trim();

  useEffect(() => {
    setRecall(open && !!trimmed); // the eyes scan while a search shows results
    return () => setRecall(false);
  }, [open, trimmed]);
  useEffect(() => () => clearTimeout(timer.current), []);

  const go = (r: Row | undefined) => {
    if (!r) return;
    palette.set({ q: text });
    toReader.current = !!r.page;
    closePalette();
    r.run();
  };

  return (
    <Dialog.Root open={open} onOpenChange={(o) => !o && (palette.set({ q: text }), closePalette())}>
      <Dialog.Portal>
        <Dialog.Backdrop className="scrim pal-scrim" />
        <Dialog.Popup
          className="palette" aria-modal="true"
          initialFocus={() => {
            input.current?.select();
            return input.current;
          }}
          finalFocus={() => { const skip = toReader.current; toReader.current = false; return skip ? false : from?.isConnected ? from : true; }}
          onKeyDown={(e) => {
            if (e.key === 'Tab') {
              e.preventDefault(); // a modal search: Tab stays on the search box, the arrows move
              input.current?.focus();
            }
          }}
        >
          <Dialog.Title className="visually-hidden">{t('Search')}</Dialog.Title>
          <Command
            shouldFilter={false}
            loop={false}
            vimBindings={false}
            value={rows[at]?.value ?? ''}
            onValueChange={(v) => setSel(Math.max(0, rows.findIndex((r) => r.value === v)))}
          >
            <Command.Input
              ref={input}
              className="pal-input"
              placeholder={t('Search pages, sections and commands')}
              aria-label={t('Search pages, sections and commands')}
              value={text}
              onValueChange={(v) => {
                setText(v);
                clearTimeout(timer.current);
                timer.current = window.setTimeout(() => {
                  setQ(v);
                  setSel(0);
                }, 120);
              }}
              onKeyDown={(e) => {
                if (e.key !== 'Enter' || e.nativeEvent.isComposing || !home) return;
                // Enter flushes the debounce and runs the selected row of what the text now finds
                if (text !== q) {
                  e.preventDefault();
                  e.stopPropagation();
                  clearTimeout(timer.current);
                  setQ(text);
                  setSel(0);
                  go(build(home, text.trim(), sections).flatMap((g) => g.rows)[0]);
                }
              }}
            />
            <ResultList groups={groups} go={go} />
            {trimmed && !rows.length && <p className="pal-empty" role="status">{t('Nothing matches. Try fewer words.')}</p>}
          </Command>
          <p className="pal-foot">{t('Enter opens, arrows move, Esc closes.')}</p>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
