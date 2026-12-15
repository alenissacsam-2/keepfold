import { Collapsible } from '@base-ui/react/collapsible';
import { ChevronRight, TerminalSquare } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from 'react';
import { flushSync } from 'react-dom';
import Button from './Button';
import IndexCard from './IndexCard';
import Mascot from './Mascot';
import { post } from './actions';
import { savePulse, toast } from './feedback';
import { reduced } from './hooks';
import { t, tn, tr } from './i18n';
import { app } from './state';
import { createStore, useStore } from './store';
import './cards.css';

/* The review card (S-2, "The review card"), shared by Needs you (R4) and Today's wrap-up (R2).
   Behaviour is app.js's (INVENTORY R4, 5.1): a roving tabindex over the cards, J and K move, Y N R
   act, S skips, never while typing; an action that is in flight blocks the next key; after an action
   focus returns to the same card index. Every text is the server's, drawn as text. */

// what outlives a redraw (INVENTORY 7.3): the skipped cards, the index to focus, a busy action, the open fold
export const skipped = new Set<string>();
export const rs = { at: -1, busy: false };
const ver = createStore({ v: 0 });
export const more = createStore({ open: false }); // reviewMoreOpen

export type Variant = 'primary' | 'secondary' | 'quiet';
export type Act = { text: string; aria: string; key?: 'y' | 'n' | 'r' | 's'; variant?: Variant; run: (card: HTMLElement | null) => unknown };
export type CardSpec = {
  id: string; // React key and data-key
  skip?: string; // the id S adds to `skipped`; none: S only moves on
  kind?: string; // the 12.5 px line: the board's name
  since?: string; // the date a line was suggested (YYYY-MM-DD): the Recent chip reads it, never the sub text
  where?: string;
  title: string;
  label?: string; // aria-label when it is not the title
  guess?: boolean;
  sub?: ReactNode;
  command?: boolean; // the sub line says "holds a command to run": a TerminalSquare, no colour
  diff?: { before?: string | null; after: string };
  lines?: string[];
  related?: { title: string; path: string }[];
  acts: Act[];
  body?: ReactNode;
};
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Cx = { commit: (view: any) => void };

/* ---- leaving: fold (height collapses, a crease shadow sweeps), drop, skip; reduced motion: none ---- */
type Leave = 'fold' | 'drop' | 'skip';
const EASE = 'cubic-bezier(0.22, 1, 0.36, 1)';
async function leave(el: HTMLElement | null, kind: Leave): Promise<() => void> {
  if (!el || reduced() || document.documentElement.dataset.input === 'key') return () => {};
  const anims: Animation[] = [];
  let sweep: HTMLElement | null = null;
  if (kind === 'skip') anims.push(el.animate({ opacity: [1, 0] }, { duration: 120, fill: 'forwards' }));
  else if (kind === 'drop') anims.push(el.animate({ opacity: [1, 0], transform: ['translateY(0)', 'translateY(8px)'] }, { duration: 160, easing: EASE, fill: 'forwards' }));
  else {
    const cs = getComputedStyle(el);
    el.classList.add('leaving');
    sweep = document.createElement('span');
    sweep.className = 'rc-sweep';
    sweep.setAttribute('aria-hidden', 'true');
    el.append(sweep);
    anims.push(sweep.animate({ transform: ['translateX(-100%)', 'translateX(100%)'] }, { duration: 220, easing: EASE, fill: 'forwards' }));
    anims.push(el.animate({
      height: [`${el.offsetHeight}px`, '0px'], opacity: [1, 0], paddingTop: [cs.paddingTop, '0px'], paddingBottom: [cs.paddingBottom, '0px'],
      marginBottom: [cs.marginBottom, '0px'], borderTopWidth: [cs.borderTopWidth, '0px'], borderBottomWidth: [cs.borderBottomWidth, '0px'],
    }, { duration: 220, easing: EASE, fill: 'forwards' }));
  }
  await Promise.all(anims.map((a) => a.finished.catch(() => {})));
  return () => {
    anims.forEach((a) => a.cancel());
    sweep?.remove();
    el.classList.remove('leaving');
  };
}

/* ---- the cards on screen, focus and keys ---- */
export const cardsIn = (root: ParentNode | null) => [...(root?.querySelectorAll<HTMLElement>('.rcard') ?? [])].filter((c) => c.getClientRects().length > 0);
const roving = (cards: HTMLElement[], k = -1) => {
  const at = k >= 0 ? k : Math.max(0, cards.findIndex((c) => c.getAttribute('tabindex') === '0'));
  cards.forEach((c, j) => c.setAttribute('tabindex', j === at ? '0' : '-1'));
  return at;
};
export function focusCard(cards: HTMLElement[], i: number) {
  if (!cards.length) return;
  const k = Math.max(0, Math.min(i, cards.length - 1));
  roving(cards, k);
  cards[k].focus();
}
const indexOf = (card: HTMLElement | null) => (card ? cardsIn(document.getElementById('main')).indexOf(card) : -1);

/** A POST answered with the section's new view: the card leaves, the view is drawn, focus stays at its index. */
export async function act(cx: Cx, card: HTMLElement | null, kind: 'keep' | 'dismiss' | 'retire', path: string, body: unknown, said: string) {
  if (rs.busy) return;
  rs.busy = true;
  try {
    const r = await post(path, body);
    if (!r) return; // post() toasted the error: the card stays
    const at = indexOf(card);
    toast.ok(said);
    if (kind === 'keep') savePulse(card); // saved: the slip flies to the rail eyes
    const done = await leave(card, kind === 'dismiss' ? 'drop' : 'fold');
    rs.at = at;
    flushSync(() => cx.commit(r));
    done();
  } finally {
    rs.busy = false;
  }
}
async function skip(card: HTMLElement | null, id: string) {
  if (rs.busy) return;
  rs.busy = true;
  try {
    const at = indexOf(card);
    const done = await leave(card, 'skip');
    rs.at = at;
    skipped.add(id);
    flushSync(() => ver.set({ v: ver.get().v + 1 }));
    done();
  } finally {
    rs.busy = false;
  }
}

/** The screen's card root: focus after an action, one card in the tab order, and the J K Y N R S keys. */
export function useCardRoot(root: RefObject<HTMLElement | null>) {
  useStore(ver);
  useLayoutEffect(() => {
    const cards = cardsIn(root.current);
    if (rs.at >= 0) {
      const at = rs.at;
      rs.at = -1;
      focusCard(cards, at);
    } else roving(cards);
  });
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || rs.busy || app.get().gone) return;
      const t = e.target as HTMLElement;
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(t.tagName) || t.isContentEditable || t.getAttribute('role') === 'radio') return;
      const k = e.key.toLowerCase();
      if (k.length !== 1 || !'jkynrs'.includes(k)) return;
      const cards = cardsIn(root.current);
      const at = cards.indexOf(document.activeElement?.closest<HTMLElement>('.rcard') as HTMLElement);
      if (k === 'j' || k === 'k') {
        e.preventDefault();
        focusCard(cards, at < 0 ? 0 : at + (k === 'j' ? 1 : -1));
        return;
      }
      if (at < 0) return;
      const b = cards[at].querySelector<HTMLElement>(`[aria-keyshortcuts="${k.toUpperCase()}"]`);
      if (k === 's') {
        e.preventDefault();
        if (b) b.click();
        else focusCard(cards, at + 1); // a card with no skip id just moves on
        return;
      }
      if (!b) return;
      e.preventDefault();
      b.click();
    };
    addEventListener('keydown', f);
    return () => removeEventListener('keydown', f);
  }, [root]);
}

/* ---- the pieces ---- */
const GUESS_TIP = t('A guess Keepfold made: not confirmed by you');
export const GuessChip = () => <span className="rc-chip" role="img" title={GUESS_TIP} aria-label={GUESS_TIP}>{t('Guess')}</span>;

// a button's keycap is drawn by CSS (data-key), so it is not part of the button's text: axe and
// speech control (WCAG 2.5.3) read the label alone
// the keys line keeps its words and draws each key as a keycap
export function KeysHelp() {
  const K = ({ k }: { k: string }) => <kbd className="keycap">{k}</kbd>;
  return (
    <p className="rc-help">
      {tr('Keys: {j} and {k} move between cards, {y} approve, {n} dismiss, {r} retire, {s} skip.', { j: <K k="J" />, k: <K k="K" />, y: <K k="Y" />, n: <K k="N" />, r: <K k="R" />, s: <K k="S" /> })}
    </p>
  );
}

const VARIANT = { y: 'primary', n: 'secondary', r: 'quiet', s: 'quiet' } as const;

/** A review card: a sheet with its kind, text, why, diff, related pages and actions. */
export function ReviewCard({ c }: { c: CardSpec }) {
  const ref = useRef<HTMLDivElement>(null);
  // one card is in the tab order even when the cards come late (a fold that just opened)
  useLayoutEffect(() => {
    const cards = cardsIn(document.getElementById('main'));
    if (cards.length && !cards.some((x) => x.getAttribute('tabindex') === '0')) roving(cards, 0);
  }, []);
  const label = c.label ?? c.title;
  const acts: Act[] = c.skip ? [...c.acts, { text: t('Skip'), aria: t('Skip: {label}', { label }), key: 's', run: (el) => skip(el, c.skip as string) }] : c.acts;
  return (
    <IndexCard
      ref={ref}
      className="rcard"
      role="group"
      aria-label={label}
      tabIndex={-1}
      data-key={c.id}
      head={(c.kind || c.where || c.guess) ? (
        <div className="rc-meta">
          {c.kind && <span className="rc-kind">{c.kind}</span>}
          {c.where && <span className="rc-where">{c.where}</span>}
          {c.guess && <GuessChip />}
        </div>
      ) : undefined}
    >
      <p className="rc-title">{c.title}</p>
      {c.sub != null && c.sub !== '' && (
        <p className="rc-sub">
          {c.command && <TerminalSquare className="rc-ico" size={16} strokeWidth={1.75} aria-hidden="true" />}
          {c.sub}
        </p>
      )}
      {c.diff && (
        <div className="rc-diff">
          {c.diff.before && (
            <p className="rc-del">
              <span className="visually-hidden">{t('Before:')} </span>
              <span aria-hidden="true" className="rc-mark">−</span>
              <del>{c.diff.before}</del>
            </p>
          )}
          <p className="rc-ins">
            <span className="visually-hidden">{t('After:')} </span>
            <span aria-hidden="true" className="rc-mark">+</span>
            <ins>{c.diff.after}</ins>
          </p>
        </div>
      )}
      {c.lines?.map((l, i) => <p key={i} className="rc-sub">{l}</p>)}
      {c.body}
      {c.related && c.related.length > 0 && (
        <p className="rc-sub rc-rel">
          {t('Related:')}{' '}
          {c.related.map((p, i) => (
            <span key={i}>
              {i > 0 && ', '}
              <Button variant="quiet" className="rc-link" aria-label={t('{title}, open in Obsidian', { title: p.title })} onClick={() => post('/api/open', { what: 'page', path: p.path })}>
                {p.title}
              </Button>
            </span>
          ))}
        </p>
      )}
      {acts.length > 0 && (
        <div className="rc-acts">
          {acts.map((a) => (
            <Button key={a.text} variant={a.variant ?? (a.key ? VARIANT[a.key] : 'secondary')} aria-label={a.aria} aria-keyshortcuts={a.key?.toUpperCase()} data-key={a.key?.toUpperCase()} onClick={() => a.run(ref.current)}>
              {a.text}
            </Button>
          ))}
        </div>
      )}
    </IndexCard>
  );
}

const CLEARED = t('That was the last one. Nothing more waits here.');
/** The cards of a board are sheets on the ground, an h2 over them; empty: one line in ink-soft. `empty` is the first-use line; a board that
 *  held cards in this view and now holds none shows `cleared` instead (RULES-13DEC: first use and cleared are two states). */
export function Group({ title, note, action, id, empty, cleared = CLEARED, children }: { title: string; note?: ReactNode; action?: ReactNode; id?: string; empty?: string; cleared?: string; children?: ReactNode }) {
  const kids = Array.isArray(children) ? children.flat(9).filter(Boolean) : children;
  const none = !kids || (Array.isArray(kids) && kids.length === 0);
  const had = useRef(false);
  if (!none) had.current = true;
  return (
    <section className="rgroup" id={id} aria-labelledby={id ? `${id}-h` : undefined}>
      <div className="rg-band">
        <h2 id={id ? `${id}-h` : undefined}>{title}</h2>
        {note != null && <span className="board-note">{note}</span>}
        {action}
      </div>
      {none ? <p className="rc-empty">{had.current ? cleared : empty}</p> : kids}
    </section>
  );
}

/** "More, only if you want (N)": a fold that opens from its trigger; open or closed is remembered. */
export function MoreFold({ n, children }: { n: number; children: ReactNode }) {
  const open = useStore(more).open;
  return (
    <Collapsible.Root className="rc-fold" open={open} onOpenChange={(o) => more.set({ open: o })}>
      <Collapsible.Trigger className="btn btn-secondary rc-fold-t">
        <ChevronRight className="rc-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
        {t('More, only if you want ({n})', { n })}
      </Collapsible.Trigger>
      <Collapsible.Panel className="rc-panel">
        <div className="rc-panel-in"><div className="rc-panel-pad">{children}</div></div>
      </Collapsible.Panel>
    </Collapsible.Root>
  );
}

/** Today's 5 or Done for today (todayBoard, app.js 2154): the view's `today` keys as cards, skips left out. */
export function TodayBoard({ cards, guesses, extra }: { cards: CardSpec[]; guesses: number; extra?: ReactNode }) {
  const gs = guesses > 0 ? tn(guesses, '{n} guess', '{n} guesses') : null;
  const waiting = guesses > 0 ? `, ${tn(guesses, '{n} is a guess', '{n} are guesses')}` : '';
  if (!cards.length) {
    return (
      <>
        <IndexCard as="section" className="rc-done" aria-labelledby="today5-h">
          <Mascot state="sleep" size={56} />
          <div>
            <h2 id="today5-h">{t('Done for today')}</h2>
            {gs && <span className="board-note">{gs}</span>}
            <p>{t('Nothing else needs you. Keepfold saves and tidies the rest itself.')}</p>
          </div>
        </IndexCard>
        {extra}
      </>
    );
  }
  return (
    <>
      <Group id="today5" title={t('Today’s 5')} note={`${t('{n} waiting', { n: cards.length })}${waiting}`}>
        <KeysHelp />
        {cards.map((c) => <ReviewCard key={c.id} c={c} />)}
      </Group>
      {extra}
    </>
  );
}
