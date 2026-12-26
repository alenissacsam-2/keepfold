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

export function answerQueue<C>(io: Io<C>) {
  const answered = new Set<string>();
  const leaving = new Set<string>(); // answered, the card is still fading: a second press on it does nothing
  const fading = new Set<Promise<void>>(); // the cards still fading: the list is not asked again before they are gone
  const jobs: Job<C>[] = [];
  const finished: Job<C>[] = []; // answers done, not yet said
  const held = new Map<Job<C>, () => void>(); // answers waiting for Undo, each with the call that closes its toast
  const told = new WeakSet<Job<C>>(); // held answers: the Undo toast said them when they were pressed
  let draining = false;
  let lastError = 0; // an error toast stays 6 s: no success toast may take its place
  let sayTimer: ReturnType<typeof setTimeout> | undefined;
  let carry: Record<string, unknown> = {}; // what an answer sends besides "done" (the forget receipt) goes into the next view

  /** The cards the owner has not answered yet. */
  const open = <T extends { id: string }>(xs: T[]): T[] => xs.filter((x) => !answered.has(x.id));

  const restore = (ids: string[]) => {
    ids.forEach((id) => { answered.delete(id); leaving.delete(id); });
    io.restored(ids);
  };

  /** The toast for the answers that finished together: its own words for one, the group's words when they share one, else a count. */
  function sayFinished() {
    const done = finished.splice(0).filter((j) => j.said);
    if (!done.length || Date.now() - lastError < 6000) return;
    if (done.length === 1) return io.ok(done[0].said!);
    const many = done.every((j) => j.many && j.many === done[0].many) ? done[0].many! : io.saved;
    io.ok(many.replace('{n}', String(done.length))); // already in the page's language; a count only
  }

  async function runJob(j: Job<C>): Promise<unknown> {
    const r = await io.post(j.path, j.body);
    if (!r) {
      lastError = Date.now();
      restore(j.ids);
      return null;
    }
    if (r.receipt_lines) carry = { receipt: r.receipt, receipt_lines: r.receipt_lines };
    j.after?.();
    if (!told.has(j)) finished.push(j);
    clearTimeout(sayTimer); // answers that end within 0.4 s of each other share a toast
    sayTimer = setTimeout(sayFinished, jobs.length ? 400 : 0);
    return r;
  }

  /** After the last answer: the list asked again and drawn in place (no skeleton, nothing dims), then the answered cards are let go. */
  async function refresh(cx: C, last: unknown) {
    const waiting = new Set([...held.keys()].flatMap((j) => j.ids)); // a held answer's card stays gone
    const mine = [...answered].filter((id) => !waiting.has(id));
    let view = last && Array.isArray((last as { today?: unknown }).today) ? last : null; // a POST that sent the view whole
    if (!view) view = await io.view().catch(() => null);
    if (!view) return; // the cards stay answered; the next refresh draws them
    const send = { ...(view as object), ...carry };
    carry = {};
    io.show(cx, send, () => mine.forEach((id) => answered.delete(id)));
  }

  async function drain() {
    if (draining) return;
    draining = true;
    try {
      while (jobs.length) {
        let cx: C | null = null, last: unknown = null;
        while (jobs.length) {
          const j = jobs.shift()!;
          cx = j.cx;
          last = await runJob(j);
        }
        io.saving?.(false); // every POST of this run has answered
        await Promise.all([...fading]); // a card that is still leaving is let go after it, never before
        if (cx) await refresh(cx, last);
      }
    } finally {
      draining = false;
      io.saving?.(false);
    }
  }

  /** Put an answer in the queue (its POST starts when the ones before it are done). `ids`: the cards it answers; `many`: the words for two or
   *  more of its kind ({n}). `now`: the cards go at once (an answer from a button that is not on the card, which has no fade of its own). */
  function enqueue(job: Job<C>, now = false) {
    const ms = job.hold && io.undo ? (io.holdMs?.() ?? 0) : 0;
    job.ids.forEach((id) => (now ? answered : leaving).add(id));
    if (ms > 0) {
      sendHeld();
      held.set(job, io.undo!(job.said ?? '', () => undo(job), () => sendHeld(job), ms));
      told.add(job);
    } else {
      io.saving?.(true);
      jobs.push(job);
      void drain();
    }
    if (now) io.drawn();
  }

  /** The held answers (or only `one`) go to the queue now. */
  function sendHeld(one?: Job<C>) {
    for (const [j, close] of [...held]) {
      if (one && j !== one) continue;
      held.delete(j); // before the close: the toast's `closed` finds nothing left to send
      close();
      io.saving?.(true);
      jobs.push(j);
    }
    void drain();
  }

  // a window that is closed or hidden must not lose a held answer (a Node test has no page to listen to)
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', () => { if (document.hidden) sendHeld(); });
    addEventListener('pagehide', () => sendHeld());
  }

  /** Undo: the card comes back where it was, nothing was sent. Too late (the answer already went out) does nothing. */
  function undo(job: Job<C>) {
    if (!held.delete(job)) return;
    restore(job.ids);
  }

  return { answered, leaving, fading, open, enqueue };
}
