import { Dialog } from '@base-ui/react/dialog';
import { Command } from 'cmdk';
import { FileText, type LucideIcon } from 'lucide-react';
import * as m from 'motion/react-m';
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { setRecall } from '../eyes';
import { toast } from '../feedback';
import { t } from '../i18n';
import { useStore } from '../store';
import { Icon, Kbd, MoonGlyph, Pill, SunGlyph } from '../kit';
import { useTheme } from '../theme';
import { marked } from '../title';
import { CSS_EASE, DUR, SPRING, canMove } from '../motion';
import { copyText } from './copy';
import { hasWord } from './aliases';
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
// Motion (4.3 #7 and #8, dash.css): the scrim fades and the box scales .98 to 1; asked by a pointer from a control (the rail's search field, the
// folded rail's icon, the dock), the box opens out of that control's own box (morphFrom). Asked by a key (Ctrl+K) or under reduced motion it has no
// movement at all; reduced motion keeps the fade.
type Row = { value: string; title: string; sub?: string; words?: string[]; right: ReactNode; icon?: LucideIcon; run: () => void; page?: true };
type Group = { heading: string; rows: Row[] };
const APP_PLACES = (['chat', 'review', 'tonight', 'settings'] as const).map((id) => ITEMS[id]);
// The app's settings pages (/manage#settings/<id>), found from every page by name or by a word a learner would type.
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
];
const KEY = (n: number) => <Kbd>{n}</Kbd>;

function build(home: Home, q: string, sections: Section[], theme: { day: boolean; toggle: () => void }): Group[] {
  const needle = q.toLowerCase();
  const out: Group[] = [];
  const secs = sections.filter((s) => !needle || hasWord(needle, s, TITLES[s] + ' ' + s));
  // the app's places (Chat, Needs you, Wrap-up, Vault & Settings) are pages of /manage, so a live dashboard links to them; a snapshot has no app
  const apps = LIVE ? APP_PLACES.filter((it) => !needle || hasWord(needle, it.id, it.label + ' ' + it.id)) : [];
  const rows: Row[] = [
    ...secs.map((s) => ({ value: 'sec:' + s, title: TITLES[s], right: KEY(sections.indexOf(s) + 1), icon: ITEMS[s].icon, run: () => show(s) })),
    ...apps.map((it) => ({ value: 'app:' + it.id, title: it.label, right: '', icon: it.icon, run: () => location.assign(hrefOf(it, 'dash')) })),
  ];
  if (!needle) return [...quiet(home, theme), ...(rows.length ? [{ heading: t('Sections'), rows }] : [])]; // an empty query: recent notes, actions, then the sections
  if (rows.length) out.push({ heading: t('Sections'), rows });
  const pages = LIVE ? SETTINGS_PAGES.filter((x) => hasWord(needle, x.id, x.title + ' ' + x.words)) : [];
  const acts = actionRows(theme).filter((r) => hasWord(needle, r.value, r.title));
  if (acts.length) out.push({ heading: t('Actions'), rows: acts });
  if (pages.length) out.push({ heading: t('Settings'), rows: pages.map((x) => ({ value: 'set:' + x.id, title: x.title, right: '', run: () => location.assign('/manage#settings/' + x.id) })) });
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
          value: 'page:' + p.id, page: true, title: String(p.title ?? p.id), sub: String(p.summary || snippet(x)), words: x.words, icon: FileText, run: () => readerBus.open(p.id, palette.get().from),
          right: (<><span className="pal-kind">{kindWord(String(p.kind))}</span>{lobe && <Pill className="pal-chip">{lobe}</Pill>}</>),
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

/**
 * Open the palette out of the control that asked for it: the box is clipped to that control's size at the top of the palette (where the search
 * input is) and carried from the control's place to its own, while the clip grows to the full box. Only transform and clip-path move, the text is
 * never scaled. Nothing runs for a key, reduced motion, or when no control asked (the box then scales .98 to 1 in CSS).
 */
function morphFrom(box: HTMLElement, from: HTMLElement | null) {
  if (!canMove() || !from?.isConnected) return;
  box.dataset.morph = ''; // CSS: no scale from the starting style while the clip does the opening, and the box is measured without it
  const f = from.getBoundingClientRect(), p = box.getBoundingClientRect();
  if (!f.width || !f.height || !p.width) { delete box.dataset.morph; return; }
  const radius = getComputedStyle(from).borderTopLeftRadius || '16px';
  const inX = Math.max(0, (p.width - f.width) / 2), inBottom = Math.max(0, p.height - f.height);
  box.animate(
    [
      { transform: `translate(${f.left + f.width / 2 - (p.left + p.width / 2)}px, ${f.top + f.height / 2 - (p.top + f.height / 2)}px)`, clipPath: `inset(0px ${inX}px ${inBottom}px ${inX}px round ${radius})` },
      { transform: 'none', clipPath: 'inset(0px 0px 0px 0px round 0px)' },
    ],
    { duration: DUR.sheetIn, easing: CSS_EASE.inOut },
  );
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
              <span className="pal-ttl">{r.icon && <Icon icon={r.icon} size={16} className="pal-ico" />}<span title={r.title}>{r.title}</span></span>
              <span className="pal-right">{r.right}</span>
              {r.sub && <span className="pal-sub" data-user-content>{r.words ? marked(r.sub, r.words).map((x, i) => (x.hit ? <b key={i}>{x.s}</b> : <Fragment key={i}>{x.s}</Fragment>)) : r.sub}</span>}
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
  const theme = useTheme();
  const [text, setText] = useState(saved);
  const [q, setQ] = useState(saved); // the debounced query the results follow
  const [sel, setSel] = useState(0);
  const timer = useRef(0);
  const toReader = useRef(false); // a page was chosen: the reader takes focus, so the palette gives none back
  const input = useRef<HTMLInputElement>(null);
  const asker = useRef(from); // the control that asked, read once when the box mounts
  asker.current = from;
  const mounted = useCallback((box: HTMLDivElement | null) => { if (box) morphFrom(box, asker.current); }, []);

  const groups = useMemo(() => (home ? build(home, q.trim(), sections, theme) : []), [home, q, sections, theme.day]); // eslint-disable-line react-hooks/exhaustive-deps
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
          ref={mounted} className="palette" aria-modal="true"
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
                  go(build(home, text.trim(), sections, theme).flatMap((g) => g.rows)[0]);
                }
              }}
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
