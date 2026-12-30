import { Dialog } from '@base-ui/react/dialog';
import { Command } from 'cmdk';
import { FileText, type LucideIcon } from 'lucide-react';
import * as m from 'motion/react-m';
import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { setRecall } from '../eyes';
import { toast } from '../feedback';
import { t } from '../i18n';
import Tip from '../Tip';
import { useStore } from '../store';
import { Icon, Kbd, MoonGlyph, Pill, SunGlyph } from '../kit';
import { useTheme } from '../theme';
import { marked } from '../title';
import { SPRING, canMove } from '../motion';
import { morphClose, morphOpen } from '../morph';
import { copyText } from './copy';
import { hasWord } from './aliases';
import { closePalette, palette } from './layers';
import { show } from './route';
import { ITEMS } from '../shell/nav';
import { LIVE } from './mode';
import { dapi } from './api';
import { TITLES, type Section } from './sections';
import { commandRows, kindWord, search, snippet, type Found } from './search';
import { readerBus } from './reader/bus';
import { dash, type Home } from './store';

// The command palette (X5): cmdk's `Command` (never `Command.Dialog`, whose Radix Dialog injects a
// style element through RemoveScroll) inside a Base UI Dialog. cmdk only lists and selects: filtering is
// ours (shouldFilter false), because the Pages group is a page search with its own ranking.
// Motion (4.3 #7 and #8, dash.css): the scrim fades and the box scales .98 to 1; asked by a pointer from a control (the rail's search field, the
// folded rail's icon, the dock), the box grows out of that control's own box and closes back into it (morph.ts: transform only, a spring that squishes a
// little, the contents fade in late). Asked by a key (Ctrl+K) or under reduced motion it has no movement at all, only a quick fade.
type Row = { value: string; title: string; sub?: string; words?: string[]; right: ReactNode; icon?: LucideIcon; run: () => void; page?: true };
type Group = { heading: string; rows: Row[] };
const APP_PLACES = (['chat', 'review', 'tonight', 'settings'] as const).map((id) => ITEMS[id]);
// The app's settings pages (#settings/<id>), found from every page by name or by a word a learner would type.
const SETTINGS_PAGES: { id: string; title: string; words: string }[] = [
  { id: 'connect', title: t('Connect AI apps'), words: 'connect claude chatgpt cursor' },
  { id: 'appearance', title: t('Appearance & sound'), words: 'theme dark light language hindi malayalam sound mascot' },
  { id: 'about', title: t('About you'), words: 'profile goals playbooks' },
  { id: 'llm', title: t('Local model'), words: 'ollama ai model' },
  { id: 'browse', title: t('Browsing'), words: 'history sites' },
  { id: 'xray', title: t('What AI apps were told'), words: 'x-ray test recall told apps' },
  { id: 'vault', title: t('Dashboard and notes folder'), words: 'export back up notes folder' },
  { id: 'status', title: t('Status'), words: 'health check updates' },
  { id: 'setup', title: t('Setup'), words: 'install first run' },
  { id: 'routines', title: t('Routines'), words: 'schedule timed jobs backup night weekly test' },
  { id: 'devices', title: t('Devices'), words: 'pair sync computers laptop phone code revoke' },
  { id: 'phone', title: t('Phone'), words: 'telegram bot capture due review remind reminders pair' },
];
const KEY = (n: number) => <Kbd>{n}</Kbd>;

function build(home: Home, q: string, sections: Section[], theme: { day: boolean; toggle: () => void }, found?: Found[]): Group[] {
  const needle = q.toLowerCase();
  const out: Group[] = [];
  const secs = sections.filter((s) => !needle || hasWord(needle, s, TITLES[s] + ' ' + s));
  // the app's places (Chat, Needs you, Wrap-up, Vault & Settings) are pages of the same document, so a live dashboard opens them in place; a snapshot has no app
  const apps = LIVE ? APP_PLACES.filter((it) => !needle || hasWord(needle, it.id, it.label + ' ' + it.id)) : [];
  const rows: Row[] = [
    ...secs.map((s) => ({ value: 'sec:' + s, title: TITLES[s], right: KEY(sections.indexOf(s) + 1), icon: ITEMS[s].icon, run: () => show(s) })),
    ...apps.map((it) => ({ value: 'app:' + it.id, title: it.label, right: '', icon: it.icon, run: () => { location.hash = it.hash; } })),
  ];
  if (!needle) return [...quiet(home, theme), ...(rows.length ? [{ heading: t('Sections'), rows }] : [])]; // an empty query: recent notes, actions, then the sections
  if (rows.length) out.push({ heading: t('Sections'), rows });
  const pages = LIVE ? SETTINGS_PAGES.filter((x) => hasWord(needle, x.id, x.title + ' ' + x.words)) : [];
  const acts = actionRows(theme).filter((r) => hasWord(needle, r.value, r.title));
  if (acts.length) out.push({ heading: t('Actions'), rows: acts });
  if (pages.length) out.push({ heading: t('Settings'), rows: pages.map((x) => ({ value: 'set:' + x.id, title: x.title, right: '', run: () => { location.hash = '#settings/' + x.id; } })) });
  const cmds = commandRows(home).filter((c) => c.cmd.toLowerCase().includes(needle) || c.desc.toLowerCase().includes(needle)).slice(0, 6);
  if (cmds.length) {
    out.push({ heading: t('Commands'), rows: cmds.map((c) => ({ value: 'cmd:' + c.cmd, title: c.cmd, sub: c.desc, right: t('Copy'), run: () => void copyText(c.cmd) })) });
  }
  const lobes = new Map((home.clusters ?? []).map((c) => [c.id, c.title]));
  const hits = search(home, needle, found).slice(0, 40);
  if (hits.length) {
    out.push({
      heading: t('Pages'),
      rows: hits.map((x) => {
        const p = x.h.p, lobe = p.cluster ? lobes.get(p.cluster) : undefined;
        return {
          value: 'page:' + p.id, page: true, title: String(p.title ?? p.id), sub: String(p.summary || snippet(x)), words: x.words, icon: FileText, run: () => readerBus.open(p.id, palette.get().from),
          right: (<><span className="pal-kind">{kindWord(String(p.kind))}</span>{lobe && lobe !== kindWord(String(p.kind)) && <Pill className="pal-chip">{lobe}</Pill>}</>),
        };
      }),
    });
  }
  return out;
}

const RECENT_PAGES = 3;
// The empty query's first groups: the newest notes, then what to do next (copy the review prompt, switch the theme).
function quiet(home: Home, theme: { day: boolean; toggle: () => void }): Group[] {
  const pages = (home.pages ?? []).filter((p) => !['me', 'session', 'rollup'].includes(p.kind))
    .sort((a, b) => String(b.updated ?? '').localeCompare(String(a.updated ?? '')) || String(a.title).localeCompare(String(b.title))).slice(0, RECENT_PAGES);
  const recent: Row[] = pages.map((p) => ({ value: 'page:' + p.id, page: true, title: String(p.title ?? p.id), right: <span className="pal-kind">{kindWord(String(p.kind))}</span>, icon: FileText, run: () => readerBus.open(p.id, palette.get().from) }));
  return [...(recent.length ? [{ heading: t('Recent'), rows: recent }] : []), { heading: t('Actions'), rows: actionRows(theme) }];
}

// The two actions: copy the review prompt, switch the theme. Both are listed on an empty query and found by their words (aliases.ts) on any other.
function actionRows(theme: { day: boolean; toggle: () => void }): Row[] {
  const review: Row = { value: 'act:review', title: t('Start review'), right: '', icon: ITEMS.study.icon, run: async () => {
    if (await copyText('/keepfold review')) toast.ok(t('Copied /keepfold review. Paste it into Claude or another AI app to start.'));
    else toast.error(t('Could not copy. Type /keepfold review in your AI app.'));
  } };
  const theming: Row = { value: 'act:theme', title: theme.day ? t('Switch to the night theme') : t('Switch to the day theme'), right: '', icon: theme.day ? MoonGlyph : SunGlyph, run: theme.toggle };
  return [review, theming];
}

// the result groups, one row each; picking a row (Enter or click) runs it
/** The rows; the selected one carries a pill that glides to the next (layoutId, spring `lens`) for a pointer and jumps for a key or reduced motion. A new query
 *  re-keys the pill, so results typed in never glide. */
function ResultList({ groups, go, sel, q }: { groups: ReturnType<typeof build>; go: (r: Row) => void; sel: string; q: string }) {
  return (
    <Command.List className="pal-list">
      {groups.map((g) => (
        <Command.Group key={g.heading} heading={g.heading} className="pal-group">
          {g.rows.map((r) => (
            <Command.Item key={r.value} value={r.value} className="pal-row" onSelect={() => go(r)}>
              {r.value === sel && <m.span layoutId={'pal-sel-' + q} className="pal-pill" aria-hidden="true" transition={canMove() ? SPRING.lens : { duration: 0 }} />}
              <span className="pal-ttl">{r.icon && <Icon icon={r.icon} size={16} className="pal-ico" />}<Tip label={r.title} side="bottom"><span>{r.title}</span></Tip></span>
              <span className="pal-right">{r.right}</span>
              {r.sub && <span className="pal-sub" data-user-content>{r.words ? marked(r.sub, r.words).map((x, i) => (x.hit ? <b key={i}>{x.s}</b> : <Fragment key={i}>{x.s}</Fragment>)) : r.sub}</span>}
            </Command.Item>
          ))}
        </Command.Group>
      ))}
    </Command.List>
  );
}

/** Enter on the search box, while the debounce still holds an older query: run the newest text now instead. */
function enterKey(e: KeyboardEvent, pending: boolean, run: () => void) {
  if (e.key !== 'Enter' || e.nativeEvent.isComposing || !pending) return;
  e.preventDefault();
  e.stopPropagation();
  run();
}

/** The pages whose text holds the words: the live app's rows carry no text, so the server looks (a snapshot has it all). Undefined until the answer for this query is in. */
function useFound(word: string, open: boolean): Found[] | undefined {
  const [got, setGot] = useState<{ q: string; hits: Found[] } | null>(null);
  useEffect(() => {
    if (!LIVE || !open || !word) return;
    let live = true;
    dapi<{ hits: Found[] }>('/api/home/find', { q: word }).then((r) => { if (live) setGot({ q: word, hits: r.hits }); }).catch(() => { /* the pages found by name stay */ });
    return () => { live = false; };
  }, [word, open]);
  return got && got.q === word ? got.hits : undefined;
}

export default function Palette({ sections }: { sections: Section[] }) {
  const { open, q: saved, from } = useStore(palette);
  const home = useStore(dash).home;
  const theme = useTheme();
  const [text, setText] = useState(saved);
  const [q, setQ] = useState(saved); // the debounced query the results follow
  const [sel, setSel] = useState(0);
  const timer = useRef(0);
  const toReader = useRef(false); // a page was chosen: the reader takes focus, so the palette gives none back
  const input = useRef<HTMLInputElement>(null);
  const asker = useRef(from); // the control that asked, read once when the box mounts
  asker.current = from;
  const box = useRef<HTMLDivElement | null>(null);
  const mounted = useCallback((el: HTMLDivElement | null) => { box.current = el; if (el) morphOpen(el, asker.current); }, []);
  useLayoutEffect(() => { if (!open && box.current) morphClose(box.current, asker.current); }, [open]);
  const found = useFound(q.trim(), open), groups = useMemo(() => (home ? build(home, q.trim(), sections, theme, found) : []), [home, q, sections, theme.day, found]); // eslint-disable-line react-hooks/exhaustive-deps
  const rows = groups.flatMap((g) => g.rows);
  const at = Math.max(0, Math.min(sel, rows.length - 1)), trimmed = q.trim(); // a live update can shorten the list: the index is clamped
  useEffect(() => {
    setRecall(open && !!trimmed); // the eyes scan while a search shows results
    return () => setRecall(false);
  }, [open, trimmed]);
  useEffect(() => () => clearTimeout(timer.current), []);

  const flush = (v: string) => { // the results follow this text now
    clearTimeout(timer.current);
    setQ(v);
    setSel(0);
  };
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
          ref={mounted} className="palette" aria-modal="true"
          initialFocus={() => { input.current?.select(); return input.current; }}
          finalFocus={() => { const skip = toReader.current; toReader.current = false; return skip ? false : from?.isConnected ? from : true; }}
          onKeyDown={(e) => { if (e.key === 'Tab') { e.preventDefault(); input.current?.focus(); } }} // a modal search: Tab stays on the search box, the arrows move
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
              className="k-line pal-input"
              placeholder={t('Search pages, sections and commands')}
              aria-label={t('Search pages, sections and commands')}
              value={text}
              onValueChange={(v) => {
                setText(v);
                clearTimeout(timer.current);
                timer.current = window.setTimeout(() => flush(v), 120);
              }}
              onKeyDown={(e) => enterKey(e, !!home && text !== q, () => {
                // Enter flushes the debounce and runs the selected row of what the text now finds
                flush(text);
                go(build(home!, text.trim(), sections, theme, text.trim() === q.trim() ? found : undefined).flatMap((g) => g.rows)[0]);
              })}
            />
            <ResultList groups={groups} go={go} sel={rows[at]?.value ?? ''} q={q} />
            {trimmed && !rows.length && <p className="pal-empty" role="status">{t('Nothing matches. Try fewer words.')}</p>}
          </Command>
          <p className="pal-foot">{t('Enter opens, arrows move, Esc closes.')}</p>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
