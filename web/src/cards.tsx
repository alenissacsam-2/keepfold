import { Collapsible } from '@base-ui/react/collapsible';
import { ChevronRight, TerminalSquare } from 'lucide-react';
import { createContext, useContext, type MouseEvent, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { Btn, HoldBtn, Kbd, Pill, Tile } from './kit';
import Tip from './Tip';
import { post } from './actions';
import { api } from './api';
import { confirmDialog, savePulse, toast } from './feedback';
import { reduced } from './hooks';
import { t, tr } from './i18n';
import { createStore } from './store';
import './cards.css';

/* The review card, shared by Needs you and Today's wrap-up. One matte tile per question: its kind, the text, why, a diff, related
   pages, and the answers. Behaviour is unchanged: a POST answers with the section's new view, which replaces the cached one; the
   card leaves, the next one comes in and focus stays at its index. Every text is the server's, drawn as text. */

// what outlives a redraw: the cards sent to the back of the queue (in the order they were sent), whether focus goes to the card
// after the next draw, a busy action (Later, which is the one answer that waits), and the card a failed answer gives back
export const skipped = new Set<string>();
export const rs = { focus: false, busy: false, back: null as string | null };
export const bump = createStore({ v: 0 }); // the queue draws again when this changes
const redraw = () => bump.set({ v: bump.get().v + 1 });

/* ---- answers: the click hands the work to a queue and the card goes at once ----
   An answer's server work can take seconds (a Create files dozens of chats), so the page never waits for it. `answered` holds the cards
   the owner has answered: the queue and the counts leave them out until the list is asked again, after the last answer settled. The POSTs
   run one after another in the order of the clicks. Each answer ends in a toast; answers that finish together share one. A failed one puts
   its card back, with the server's words in the toast. */
export const answered = new Set<string>();
const leaving = new Set<string>(); // answered, the card is still fading: a second press on it does nothing
const fading = new Set<Promise<void>>(); // the cards still fading: the list is not asked again before they are gone
/** The cards the owner has not answered yet. */
export const open = <T extends { id: string }>(xs: T[]): T[] => xs.filter((x) => !answered.has(x.id));

type Job = { cx: Cx; ids: string[]; path: string; body: unknown; said?: string; many?: string; after?: () => void };
const jobs: Job[] = [];
let draining = false;
let lastError = 0; // an error toast stays 6 s: no success toast may take its place
const finished: Job[] = []; // answers done, not yet said
let sayTimer = 0;
let carry: Record<string, unknown> = {}; // what an answer sends besides "done" (the forget receipt) goes into the next view

const restore = (ids: string[]) => {
  ids.forEach((id) => { answered.delete(id); leaving.delete(id); });
  rs.back = ids[0] ?? null;
  rs.focus = true;
  redraw();
};

/** The toast for the answers that finished together: its own words for one, the group's words when they share one, else a count. */
function sayFinished() {
  const done = finished.splice(0).filter((j) => j.said);
  if (!done.length || Date.now() - lastError < 6000) return;
  if (done.length === 1) return toast.ok(done[0].said!);
  const many = done.every((j) => j.many && j.many === done[0].many) ? done[0].many! : t('{n} answers saved.');
  toast.ok(many.replace('{n}', String(done.length))); // already in the page's language; a count only
}

async function runJob(j: Job): Promise<unknown> {
  const r = await post(j.path, j.body);
  if (!r) {
    lastError = Date.now(); // post() toasted the error
    restore(j.ids);
    return null;
  }
  if (r.receipt_lines) carry = { receipt: r.receipt, receipt_lines: r.receipt_lines };
  j.after?.();
  finished.push(j);
  clearTimeout(sayTimer); // answers that end within 0.4 s of each other share a toast
  sayTimer = window.setTimeout(sayFinished, jobs.length ? 400 : 0);
  return r;
}

/** After the last answer: the list asked again and drawn in place (no skeleton, nothing dims), then the answered cards are let go. */
async function refresh(cx: Cx, last: unknown) {
  const mine = [...answered];
  let view = last && Array.isArray((last as { today?: unknown }).today) ? last : null; // a POST that sent the view whole
  if (!view) view = await api('/api/review').catch(() => null);
  if (!view) return; // the cards stay answered; the next refresh draws them
  const send = { ...(view as object), ...carry };
  carry = {};
  rs.focus = true;
  flushSync(() => {
    cx.commit(send);
    mine.forEach((id) => answered.delete(id));
    redraw();
  });
}

async function drain() {
  if (draining) return;
  draining = true;
  try {
    while (jobs.length) {
      let cx: Cx | null = null, last: unknown = null;
      while (jobs.length) {
        const j = jobs.shift()!;
        cx = j.cx;
        last = await runJob(j);
      }
      await Promise.all([...fading]); // a card that is still leaving is let go after it, never before
      if (cx) await refresh(cx, last);
    }
  } finally {
    draining = false;
  }
}

/** Put an answer in the queue (its POST starts when the ones before it are done). `ids`: the cards it answers; `many`: the words for two or
 *  more of its kind ({n}). `now`: the cards go at once (an answer from a button that is not on the card, which has no fade of its own). */
export function enqueue(job: Job, now = false) {
  job.ids.forEach((id) => (now ? answered : leaving).add(id));
  jobs.push(job);
  if (now) { rs.focus = true; redraw(); }
  void drain();
}

export type Variant = 'primary' | 'secondary' | 'ghost';
export type Act = { text: string; aria: string; key?: 'y' | 'n' | 'r' | 's'; variant?: Variant; hold?: boolean; run: (card: HTMLElement | null) => unknown };
export type CardSpec = {
  id: string; // React key and data-key
  skip?: string; // the id Later puts in `skipped`; none: the card's own id
  kind?: string; // the board's name
  since?: string; // the date a line was suggested (YYYY-MM-DD): the Recent chip reads it, never the sub text
  where?: string;
  title: string;
  label?: string; // aria-label when it is not the title
  guess?: boolean;
  sub?: ReactNode;
  why?: string; // why this card is in the queue
  change?: string; // what answering the primary button changes
  command?: boolean; // the sub line says "holds a command to run": a TerminalSquare, no colour
  diff?: { before?: string | null; after: string };
  lines?: string[];
  related?: { title: string; path: string }[];
  acts: Act[];
  body?: ReactNode;
};
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Cx = { commit: (view: any) => void };

/** Whether the queue holds more than this card: only then is there a "Later" (a card alone has nowhere to go back to). */
export const QueueCtx = createContext(false);

/* ---- leaving: keep fades (the slip flies to the rail eyes), dismiss drops 8 px, later fades fast; reduced motion or keys: none ---- */
type Leave = 'keep' | 'drop' | 'skip';
const EASE = 'cubic-bezier(0.22, 1, 0.36, 1)';
async function leave(el: HTMLElement | null, kind: Leave) {
  if (!el || reduced() || document.documentElement.dataset.input === 'key') return () => {};
  const a = kind === 'drop'
    ? el.animate({ opacity: [1, 0], transform: ['translateY(0)', 'translateY(8px)'] }, { duration: 160, easing: EASE, fill: 'forwards' })
    : el.animate({ opacity: [1, 0] }, { duration: kind === 'skip' ? 120 : 160, fill: 'forwards' });
  await a.finished.catch(() => {});
  return () => a.cancel();
}

/** An answer: the card leaves at once and the next one is ready; the POST goes in the queue (see `enqueue`). `many`: the toast's words when two or more of its kind finish together. */
export async function act(cx: Cx, card: HTMLElement | null, kind: 'keep' | 'dismiss' | 'retire', path: string, body: unknown, said: string, many?: string) {
  const id = card?.dataset.key;
  if (!id || leaving.has(id) || answered.has(id)) return;
  enqueue({ cx, ids: [id], path, body, said, many });
  if (kind === 'keep') savePulse(card); // saved: the slip flies to the rail eyes
  const fade = (async () => {
    const done = await leave(card, kind === 'dismiss' ? 'drop' : 'keep');
    if (leaving.delete(id)) { // else the answer failed meanwhile and the card stays
      answered.add(id);
      rs.focus = true;
      flushSync(redraw);
    }
    done();
  })();
  fading.add(fade);
  await fade;
  fading.delete(fade);
}
/** Later: the card goes to the back of the queue; nothing is sent. */
async function later(card: HTMLElement | null, id: string) {
  if (rs.busy) return;
  rs.busy = true;
  try {
    const done = await leave(card, 'skip');
    rs.focus = true;
    skipped.delete(id);
    skipped.add(id);
    flushSync(() => bump.set({ v: bump.get().v + 1 }));
    done();
  } finally {
    rs.busy = false;
  }
}

/* ---- the pieces ---- */
const GUESS_TIP = t('A guess Keepfold made: not confirmed by you');
export const GuessChip = () => <Tip label={GUESS_TIP} side="top"><Pill className="rc-guess" role="img" aria-label={GUESS_TIP}>{t('Guess')}</Pill></Tip>;

// a button's keycap is drawn by CSS (data-key), so it is not part of the button's text: axe and
// speech control (WCAG 2.5.3) read the label alone; the keys line keeps its words and draws each key as a keycap
const KEY_WORD = { y: t('approve'), n: t('dismiss'), r: t('retire'), s: t('later') } as const;
/** The keys line: only the keys the focused card answers to (`keys`), and J and K when the queue has a card to move to. */
export function KeysHelp({ keys, moves }: { keys: readonly string[]; moves: boolean }) {
  const K = ({ k }: { k: string }) => <Kbd>{k}</Kbd>;
  const parts = [
    ...(moves ? [tr('{j} and {k} move between cards', { j: <K k="J" />, k: <K k="K" /> })] : []),
    ...(['y', 'n', 'r', 's'] as const).filter((k) => keys.includes(k)).map((k) => tr('{key} {what}', { key: <K k={k.toUpperCase()} />, what: KEY_WORD[k] })),
  ];
  if (!parts.length) return null;
  return (
    <p className="rc-help t-raw">
      {t('Keys:')} {parts.map((p, i) => <span key={i}>{i > 0 && ', '}{p}</span>)}.
    </p>
  );
}

/** A click whose answer is a promise marks its button busy until it settles (aria-busy; a second click is ignored). Never `disabled`: that would drop keyboard focus to the page. */
const press = (a: Act) => (e: MouseEvent<HTMLElement>) => {
  const b = e.currentTarget;
  if (b.getAttribute('aria-busy') === 'true') return;
  const r = a.run(b.closest<HTMLElement>('.rcard'));
  if (!r || typeof (r as Promise<unknown>).then !== 'function') return;
  b.setAttribute('aria-busy', 'true');
  const done = () => b.removeAttribute('aria-busy');
  (r as Promise<unknown>).then(done, done);
};

const cardEl = (id: string) => document.querySelector<HTMLElement>(`.rcard[data-key="${CSS.escape(id)}"]`);
const VARIANT = { y: 'primary', n: 'secondary', r: 'ghost', s: 'ghost' } as const;
const SOUND = { y: 'keep', n: 'skip', r: 'skip', s: 'skip' } as const;

/** A review card: a matte tile with its kind, text, why, diff, related pages and answers. */
export function ReviewCard({ c }: { c: CardSpec }) {
  const more = useContext(QueueCtx);
  const label = c.label ?? c.title;
  const acts: Act[] = more ? [...c.acts, { text: t('Later'), aria: t('Later: {label}', { label }), key: 's', run: (el) => later(el, c.skip ?? c.id) }] : c.acts;
  return (
    <Tile as="article" className="rcard" role="group" aria-label={label} tabIndex={-1} data-key={c.id}>
      <p className="rc-title t-title">{c.title}</p>
      {(c.kind || c.where || c.guess) && (
        <div className="rc-meta">
          {c.kind && <span className="rc-kind">{c.kind}</span>}
          {c.where && <span className="rc-where">{c.where}</span>}
          {c.guess && <GuessChip />}
        </div>
      )}
      {c.sub != null && c.sub !== '' && (
        <p className="rc-sub">
          {c.command && <TerminalSquare className="rc-ico" size={16} strokeWidth={1.8} aria-hidden="true" />}
          {c.sub}
        </p>
      )}
      {c.why && <p className="rc-why"><span className="rc-why-k">{t('Why it is here:')}</span> {c.why}</p>}
      {c.change && <p className="rc-why"><span className="rc-why-k">{t('What it changes:')}</span> {c.change}</p>}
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
              <button type="button" className="rc-link" aria-label={t('{title}, open in Obsidian', { title: p.title })} onClick={() => post('/api/open', { what: 'page', path: p.path })}>
                {p.title}
              </button>
            </span>
          ))}
        </p>
      )}
      {acts.length > 0 && (
        <div className="rc-acts">
          {acts.map((a) => a.hold ? (
            <HoldBtn key={a.text} variant="ghost" aria-label={a.aria} data-key={a.key?.toUpperCase()} data-sound={a.key ? SOUND[a.key] : undefined}
              onHold={() => void a.run(cardEl(c.id))}
              onOpen={() => confirmDialog({ title: t('Forget this line?'), ok: t('Forget'), cancelFirst: true, run: () => a.run(cardEl(c.id)), body: <p>{t('It is removed everywhere Keepfold keeps it. This cannot be undone.')}</p> })}>
              {a.text}
            </HoldBtn>
          ) : (
            <Btn key={a.text} variant={a.variant ?? (a.key ? VARIANT[a.key] : 'secondary')} data-later={a.key === 's' || undefined}
              aria-label={a.aria} aria-keyshortcuts={a.key?.toUpperCase()} data-key={a.key?.toUpperCase()} data-sound={a.key ? SOUND[a.key] : undefined}
              onClick={press(a)}>
              {a.text}
            </Btn>
          ))}
        </div>
      )}
    </Tile>
  );
}

/** A small fold inside a card ("Show the 4 chats"): the trigger is a quiet text button, the panel opens by a grid row going 0fr to 1fr. */
export function Fold({ label, children, defaultOpen }: { label: string; children: ReactNode; defaultOpen?: boolean }) {
  return (
    <Collapsible.Root className="rc-shown" defaultOpen={defaultOpen}>
      <Collapsible.Trigger className="rc-link rc-fold-t">
        <ChevronRight className="rc-chev" size={16} strokeWidth={1.8} aria-hidden="true" />
        {label}
      </Collapsible.Trigger>
      <Collapsible.Panel className="rc-panel">
        <div className="rc-panel-in">{children}</div>
      </Collapsible.Panel>
    </Collapsible.Root>
  );
}
