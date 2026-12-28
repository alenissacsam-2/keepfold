/* ---- answers: the click hands the work to a queue and the card goes at once ----
   An answer's server work can take seconds (a Create files dozens of chats), so the page never waits for it. `answered` holds the cards
   the owner has answered: the screen leaves them out until the list is asked again, after the last answer settled. The POSTs run one
   after another in the order of the clicks. Each answer ends in a toast; answers that finish together share one. A failed one puts its
   card back, with the server's words in the toast.
   An answer with `hold` waits for the toast that offers Undo: the card stays gone, and Undo puts it back where it was with nothing sent. The POST
   goes when the toast closes (`closed`; the toast pauses its timer while hovered or focused), or at once on a new answer or a hidden window, which
   close the toast too (the `close` that `undo` returned), so Undo is never on screen for an answer already sent. A screen that gives no `undo` posts at once as before.
   One queue for every screen that answers a card (Needs you, Today's wrap-up, Home): a screen passes how it posts, how it asks the list
   again and how it draws; nothing here knows React or a page. */

export type Job<C> = { cx: C; ids: string[]; path: string; body: unknown; said?: string; many?: string; after?: () => void; hold?: boolean };

export type Io<C> = {
  /** One POST; null when it failed (the screen has toasted the error). */
  post: (path: string, body: unknown) => Promise<any | null>; // eslint-disable-line @typescript-eslint/no-explicit-any
  /** The list asked again; null when it cannot be. */
  view: () => Promise<object | null>;
  /** The words of a group of answers when their jobs gave none ({n}). */
  saved: string;
  ok: (text: string) => void;
  /** Draw `view`, and let the answered cards go (call `release` in the same draw). */
  show: (cx: C, view: unknown, release: () => void) => void;
  /** An answer failed: these cards are back. */
  restored: (ids: string[]) => void;
  /** Answers are being saved (true) or all are saved (false): the screen may show it. */
  saving?: (on: boolean) => void;
  /** The cards left at once: draw the list again. */
  drawn: () => void;
  /** The longest a held answer waits for Undo, in ms (0: it is not held). */
  holdMs?: () => number;
  /** The toast that offers Undo: `said` with an Undo button that calls `undo`, open for `ms`. `closed` runs whenever it closes; returns a way to close it. */
  undo?: (said: string, undo: () => void, closed: () => void, ms: number) => () => void;
};

/** What the queue holds between calls; the functions below read and change it, `answerQueue` makes one. */
type Q<C> = {
  answered: Set<string>;
  leaving: Set<string>; // answered, the card is still fading: a second press on it does nothing
  fading: Set<Promise<void>>; // the cards still fading: the list is not asked again before they are gone
  jobs: Job<C>[];
  finished: Job<C>[]; // answers done, not yet said
  held: Map<Job<C>, () => void>; // answers waiting for Undo, each with the call that closes its toast
  told: WeakSet<Job<C>>; // held answers: the Undo toast said them when they were pressed
  draining: boolean;
  lastError: number; // an error toast stays 6 s: no success toast may take its place
  sayTimer: ReturnType<typeof setTimeout> | undefined;
  carry: Record<string, unknown>; // what an answer sends besides "done" (the forget receipt) goes into the next view
};

function restore<C>(io: Io<C>, q: Q<C>, ids: string[]) {
  ids.forEach((id) => { q.answered.delete(id); q.leaving.delete(id); });
  io.restored(ids);
}

/** The toast for the answers that finished together: its own words for one, the group's words when they share one, else a count. */
function sayFinished<C>(io: Io<C>, q: Q<C>) {
  const done = q.finished.splice(0).filter((j) => j.said);
  if (!done.length || Date.now() - q.lastError < 6000) return;
  if (done.length === 1) return io.ok(done[0].said!);
  const many = done.every((j) => j.many && j.many === done[0].many) ? done[0].many! : io.saved;
  io.ok(many.replace('{n}', String(done.length))); // already in the page's language; a count only
}

async function runJob<C>(io: Io<C>, q: Q<C>, j: Job<C>): Promise<unknown> {
  const r = await io.post(j.path, j.body);
  if (!r) {
    q.lastError = Date.now();
    restore(io, q, j.ids);
    return null;
  }
  if (r.receipt_lines) q.carry = { receipt: r.receipt, receipt_lines: r.receipt_lines };
  j.after?.();
  if (!q.told.has(j)) q.finished.push(j);
  clearTimeout(q.sayTimer); // answers that end within 0.4 s of each other share a toast
  q.sayTimer = setTimeout(() => sayFinished(io, q), q.jobs.length ? 400 : 0);
  return r;
}

/** After the last answer: the list asked again and drawn in place (no skeleton, nothing dims), then the answered cards are let go. */
async function refresh<C>(io: Io<C>, q: Q<C>, cx: C, last: unknown) {
  const waiting = new Set([...q.held.keys()].flatMap((j) => j.ids)); // a held answer's card stays gone
  const mine = [...q.answered].filter((id) => !waiting.has(id));
  let view = last && Array.isArray((last as { today?: unknown }).today) ? last : null; // a POST that sent the view whole
  if (!view) view = await io.view().catch(() => null);
  if (!view) return; // the cards stay answered; the next refresh draws them
  const send = { ...(view as object), ...q.carry };
  q.carry = {};
  io.show(cx, send, () => mine.forEach((id) => q.answered.delete(id)));
}

async function drain<C>(io: Io<C>, q: Q<C>) {
  if (q.draining) return;
  q.draining = true;
  try {
    while (q.jobs.length) {
      let cx: C | null = null, last: unknown = null;
      while (q.jobs.length) {
        const j = q.jobs.shift()!;
        cx = j.cx;
        last = await runJob(io, q, j);
      }
      io.saving?.(false); // every POST of this run has answered
      await Promise.all([...q.fading]); // a card that is still leaving is let go after it, never before
      if (cx) await refresh(io, q, cx, last);
    }
  } finally {
    q.draining = false;
    io.saving?.(false);
  }
}

/** The held answers (or only `one`) go to the queue now. */
function sendHeld<C>(io: Io<C>, q: Q<C>, one?: Job<C>) {
  for (const [j, close] of [...q.held]) {
    if (one && j !== one) continue;
    q.held.delete(j); // before the close: the toast's `closed` finds nothing left to send
    close();
    io.saving?.(true);
    q.jobs.push(j);
  }
  void drain(io, q);
}

/** Undo: the card comes back where it was, nothing was sent. Too late (the answer already went out) does nothing. */
function undo<C>(io: Io<C>, q: Q<C>, job: Job<C>) {
  if (!q.held.delete(job)) return;
  restore(io, q, job.ids);
}

/** Put an answer in the queue (its POST starts when the ones before it are done). `ids`: the cards it answers; `many`: the words for two or
 *  more of its kind ({n}). `now`: the cards go at once (an answer from a button that is not on the card, which has no fade of its own). */
function enqueue<C>(io: Io<C>, q: Q<C>, job: Job<C>, now = false) {
  const ms = job.hold && io.undo ? (io.holdMs?.() ?? 0) : 0;
  job.ids.forEach((id) => (now ? q.answered : q.leaving).add(id));
  if (ms > 0) {
    sendHeld(io, q);
    q.held.set(job, io.undo!(job.said ?? '', () => undo(io, q, job), () => sendHeld(io, q, job), ms));
    q.told.add(job);
  } else {
    io.saving?.(true);
    q.jobs.push(job);
    void drain(io, q);
  }
  if (now) io.drawn();
}

export function answerQueue<C>(io: Io<C>) {
  const q: Q<C> = {
    answered: new Set(), leaving: new Set(), fading: new Set(), jobs: [], finished: [], held: new Map(), told: new WeakSet(),
    draining: false, lastError: 0, sayTimer: undefined, carry: {},
  };

  /** The cards the owner has not answered yet. */
  const open = <T extends { id: string }>(xs: T[]): T[] => xs.filter((x) => !q.answered.has(x.id));

  // a window that is closed or hidden must not lose a held answer (a Node test has no page to listen to)
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', () => { if (document.hidden) sendHeld(io, q); });
    addEventListener('pagehide', () => sendHeld(io, q));
  }

  return { answered: q.answered, leaving: q.leaving, fading: q.fading, open, enqueue: (job: Job<C>, now = false) => enqueue(io, q, job, now) };
}
