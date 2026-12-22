"""The night's `extract` pass: tier 0 over the chat backlog, no model.

Each tick (`tick`, from night.passes while `app.night` is on) reads at most BATCH chat pages
(safety_net.chat_of) the ledger has not settled, newest first (the day in a `chat-<day>-…` id,
else the file's mtime: stats only), until the tick's deadline. A page is settled while its
(mtime_ns, size) is the one its `extract` row holds and the row is done at a known `ext`,
skipped or failed; an `owner` row is left alone for good, and a capped one waits for its
`retry_at`. A recent chat (tier 0 done at EXT) also needs its proposals row (night.proposals'
PASS, ext proposals.EXT), so an EXT bump re-reads for guesses only and a proposals.EXT bump for
proposals only. A page whose body hash did not change (only its frontmatter or Topics line
did) gets its new sig and nothing else. A run holds LOCK: a second one at the same time exits
at once with `busy`.

A chat is skipped, with a row saying why and no text kept, when it is private (checked first:
a private page's body is never hashed or read), not a chat, memory was off, its category is
not cloud, it names a hidden concept (safety_net.skip_reason, whose own 7-day rule this pass
replaces), an AI app harvested it (harvest.fold: tier 2 done) or it is a folded copy.
A coding page is read only through its "In my words" lines, and no page's assistant text is
ever read (night.proposals.user_turns).

- A chat whose last turn is at most RECENT_DAYS old: fact_harvest.tier0's lines become
  guesses through fact_harvest._save (an inferred about-me line: tier agent, served "(ask)"),
  stamped `producer: night_facts`, `ext` and `(since <the chat's day>)` (claims.stamp_since).
  Its decision and project phrases (`candidates`) become proposals (night.proposals.make),
  within `caps(PAGES)`. A chat with more lines (or candidates) than `caps` leaves today is
  not taken further: its row waits (`todo`, why `capped`) RETRY_S and it is read again.
- An older chat: only the //pref, //fact and //forget lines the owner typed at a line start,
  each proposed (tags.SAID["import"]: every forget is a Review card), keyed by its
  turn's day as chat_import keys them, so a tag the import already proposed adds nothing.

`caps(producer)` is the one fold for the night's daily limits and where a producer stands
against them (guesses today, unconfirmed live, proposals today and waiting, and the pause rule over
its decided cards); a later trust ladder replaces it. The ledger is seeded once from the safety
net's and the fact harvest's stores (night.ledger.Ledger.seed), so a chat their tier 0 read
is not read again."""

from __future__ import annotations

import re
import time
from collections import Counter
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from keepfold import chat_import, fact_harvest, harvest, planner, review, tags, undo, work_order
from keepfold import safety_net as sn
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.night import proposals
from keepfold.night.ledger import DAY, Ledger, key, legacy
from keepfold.vault import Note, Vault, VaultError, is_private

PASS = "extract"
EXT, EXT_TAGS = "t0.1", "tags.1"  # the extractor of a recent chat (tier 0), of an older one
KNOWN = (EXT, EXT_TAGS, "legacy")  # a done row at another ext is read again
BATCH = 200  # chats read a tick
RECENT_DAYS = 14  # guesses only from chats this new; older ones give tags only
RETRY_S = 3600  # a capped chat waits this long before it is read again
LOCK, BUSY = ".keepfold/night-extract.lock", "A night extract pass is already running."
FACTS, PAGES = "night_facts", proposals.PRODUCER  # the night's review producers
# The daily limits: guesses a Keepfold day and unconfirmed live; proposals a day (the low
# end of 3-5) and waiting; the pause rule's numbers are review.ledger's
L1 = {
    "guesses_day": 5,
    "unconfirmed": 10,
    "proposals_day": 3,
    "open_max": 10,
    "undo_run": review.UNDO_RUN,
    "reject_share": review.REJECT_SHARE,
    "reject_over": review.REJECT_OVER,
}
_ID_DAY = re.compile(r"chat-(\d{4}-\d{2}-\d{2})-")
_NO_AGE = datetime(1970, 1, 8, tzinfo=UTC)  # skip_reason's 7-day rule never fires at this "now"


# ---- caps ---------------------------------------------------------------------------------


def caps(
    producer: str, events, vault: Vault, now: datetime | None = None, legacy: dict | None = None
) -> dict:
    """The daily limits for `producer`, and its standing as a fold over `events`:
    `guesses` saved today and `unconfirmed` still in effect (its guess changes, undo.Fold),
    `proposals` made today and `open` (its `proposed` events with no decide or dismiss click
    on their pid, made in the last proposals.OPEN_DAYS); `accept`, `reject` and `paused` are
    the review ledger's (review.ledger, with `legacy`: night.ledger.legacy); `guesses_left` and
    `proposals_left` are 0 while paused."""
    now = now or datetime.now(UTC)
    events = list(events)
    fresh = local_day(now - timedelta(days=proposals.OPEN_DAYS))
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    standing = _Standing(local_day(now), voided, undo.Fold(vault, events))
    for e in events:
        standing.add(producer, e)
    n = standing.counts
    rr10 = review.ledger(events, legacy, now).get(producer) or {
        "accept": 0,
        "reject": 0,
        "paused": False,
    }
    n["open"] = sum(
        pid not in standing.answered and day > fresh for pid, day in standing.asked.items()
    )
    left = {
        "guesses_left": min(L1["guesses_day"] - n["guesses"], L1["unconfirmed"] - n["unconfirmed"]),
        "proposals_left": min(L1["proposals_day"] - n["proposals"], L1["open_max"] - n["open"]),
    }
    return {
        **L1,
        **{k: n[k] for k in ("guesses", "unconfirmed", "proposals", "open")},
        **rr10,
        **{k: 0 if rr10["paused"] else max(0, v) for k, v in left.items()},
    }


class _Standing:
    """What `caps` counts while it reads the log once: one producer's guesses and proposals."""

    def __init__(self, today: str, voided: set, fold: undo.Fold):
        self.today, self.voided, self.fold = today, voided, fold
        self.counts: Counter = Counter()
        self.asked: dict[str, str] = {}  # proposal pid -> the day it was made
        self.answered: set = set()  # pids the owner decided or dismissed

    def add(self, producer: str, e: dict) -> None:
        """Count event `e` when `producer` made it."""
        c, p, eid = undo._change(e), undo._payload(e), e.get("id")
        if producer not in (c.get("producer"), p.get("producer")):
            return
        n = self.counts
        if undo._guess(e):
            n["guesses"] += e.get("day") == self.today  # an undone one counts too: no loop
            n["unconfirmed"] += eid not in self.voided and self.fold.in_effect(e)
        elif eid in self.voided:
            return
        elif (
            e.get("kind") == "log" and p.get("kind") == "proposed" and isinstance(p.get("pid"), str)
        ):
            n["proposals"] += e.get("day") == self.today
            self.asked[p["pid"]] = e.get("day") or ""
        elif (
            c.get("confirm") == "clicked"
            and c.get("tool") in ("decide", "dismiss")
            and c.get("id") == "night"
        ):
            self.answered.add(c.get("hash"))


# ---- the pass -----------------------------------------------------------------------------


class _Seen(NamedTuple):
    """A chat page as this tick read it: its note, its sig and its body hash."""

    note: Note
    sig: str
    h: str


def _waits(r: dict | None, sig: str, now: float, known=KNOWN) -> bool:
    """Is the page whose row is `r` nothing to do at `sig` (the module docstring)?"""
    if r is None:
        return False
    if r["state"] == "owner":
        return True
    if r["sig"] != sig:
        return False
    if r["state"] == "done":
        return r["tier"] is not None and r["tier"] >= 0 and r["ext"] in known
    if r["state"] == "todo":
        return (r["retry_at"] or 0) > now
    return r["state"] in ("skip", "failed", "quarantined")


def _newest(path, sig: str) -> tuple[str, str]:
    m = _ID_DAY.match(path.stem)
    day = m[1] if m else local_day(datetime.fromtimestamp(int(sig.split(":")[0]) / 1e9, UTC))
    return day, path.stem


def _tags(body: str, turns: list[str]) -> list[tuple[str, str, str]]:
    """(tag, text, day) of the //tags typed at a line start of `turns` (as chat_import.Chat.turn
    finds them), each dated by its turn's `### ` heading (the import's key day), at most
    chat_import.TAGS."""
    out: list[tuple[str, str, str]] = []
    for t in turns:
        typed = "\n".join(x for x in t.splitlines() if x.lstrip().startswith("//"))
        if not typed:
            continue
        day = _turn_day(body, t)
        out += [
            i for tag, x in tags.find(typed) if tag != "off" and (i := (tag, x, day)) not in out
        ]
    return out[: chat_import.TAGS]


def _turn_day(body: str, turn: str) -> str:
    """The Keepfold day of the `### ` heading above `turn` in `body`, "" when it has none."""
    at = body.find(turn.split("\n", 1)[0])
    heads = list(sn._AT.finditer(body, 0, max(at, 0)))
    try:
        return (
            local_day(datetime.strptime(heads[-1][1], "%Y-%m-%d %H:%M").astimezone())
            if heads
            else ""
        )
    except ValueError:
        return ""


def _wants(r: dict | None) -> bool:
    """Does a page whose `extract` row is `r` (tier 0 done, here or by the fact harvest before
    the night took over: `legacy`) also need its proposals row?"""
    return r is not None and r["state"] == "done" and r["ext"] in (EXT, "legacy")


def _resig(
    led: Ledger, pass_: str, seen: _Seen, r: dict | None, now: float, *, known=KNOWN
) -> bool:
    """Row `r` of `pass_` takes the sig of `seen` when its body hash is its own and it is
    settled: True (nothing to do); else False."""
    if r is None or r["hash"] != seen.h or not _waits({**r, "sig": seen.sig}, seen.sig, now, known):
        return False
    if r["sig"] != seen.sig:
        led.put(
            pass_,
            seen.note.id,
            r["state"],
            sig=seen.sig,
            hash=seen.h,
            tier=r["tier"],
            ext=r["ext"],
            why=r["why"],
            tries=r["tries"],
            retry_at=r["retry_at"],
            at=r["at"],
        )
    return True


def run(
    vault: Vault,
    *,
    now: datetime | None = None,
    until: float | None = None,
    guard=None,
    ledger: Ledger | None = None,
    batch: int = BATCH,
) -> Counter:
    """One tick of the pass (the module docstring). `until`: a time.monotonic() deadline, after
    which no chat is read; `guard`: a lock held while writing (the app's Review lock). Counts:
    chats, skipped_<why>, facts, candidates, proposed, capped, capped_proposals, tags, left
    (not read this tick), fact_harvest._save's saved, review and not_saved; {busy: 1} when
    another run holds LOCK."""
    try:
        with vault.job_lock(LOCK, 0, BUSY):
            return _run(vault, now or datetime.now(UTC), until, guard, ledger, batch=batch)
    except VaultError as e:
        if e.code != "busy":
            raise
        return Counter(busy=1)


def tick(app, until: float) -> Counter:
    """The app's tick (night.passes `fn(app, until)`): `run` on its vault under its Review
    lock."""
    return run(Vault(app.root), until=until, guard=app.reviewing)


def _run(vault, now, until, guard, ledger, *, batch) -> Counter:
    led = ledger or Ledger(vault)
    try:
        todo = _todo(vault, led, now.timestamp())
        if not todo:
            return Counter()
        job = _Chats(vault, led, now, until, batch)
        for path, sig, r, q in todo:
            job.take(path, sig, r, q)
        job.save(guard)
        return job.out
    finally:
        if ledger is None:
            led.close()


def _todo(vault: Vault, led: Ledger, at: float) -> list[tuple]:
    """(path, sig, extract row, proposals row) of each chat page not settled: pinned and most needed
    first (work_order), a chat never read before one read again, then newest first."""
    led.seed(vault, PASS)
    rows = {r["item"]: r for r in led.items(PASS)}
    qrows = {r["item"]: r for r in led.items(proposals.PASS)}
    todo = []
    for path in vault.note_paths("resource"):
        try:
            st = path.stat()
        except OSError:
            continue
        sig, k = f"{st.st_mtime_ns}:{st.st_size}", key(path.stem)
        r, q = rows.get(k), qrows.get(k)
        if not _waits(r, sig, at) or (_wants(r) and not _waits(q, sig, at, (proposals.EXT,))):
            todo.append((path, sig, r, q))
    todo.sort(key=lambda x: _newest(*x[:2]), reverse=True)
    if not todo:
        return todo
    need = work_order.load(
        vault, Catalog.load(vault), EventLog(vault).iter_events(), local_day(datetime.now(UTC))
    )
    never_read = {x[0].stem: 2.0 for x in todo if x[2] is None}
    return need.order(todo, gain=never_read, of=lambda x: x[0].stem)


class _Chats:
    """One tick over the chat backlog: `take` reads each chat and gathers what to write, `save`
    then writes it all. The ledger rows go last, so a crash reads the chat again."""

    def __init__(self, vault: Vault, led: Ledger, now: datetime, until: float | None, batch: int):
        self.vault, self.led, self.until, self.batch = vault, led, until, batch
        self.at = now.timestamp()
        self.out: Counter = Counter()
        events = list(EventLog(vault).iter_events())
        old = legacy(led)
        self.left = caps(FACTS, events, vault, now, old)["guesses_left"]
        self.pleft = caps(PAGES, events, vault, now, old)["proposals_left"]
        self.attended, _, self.copies = harvest.fold(events)
        self.ctx, cat = chat_import.Ctx(vault), Catalog.load(vault)
        self.hidden = sn.hidden_pattern(cat, planner.hidden(vault, cat))
        self.cut = local_day(now - timedelta(days=RECENT_DAYS))
        self.found: list = []  # (page, *fact) to save as guesses
        self.since: dict[str, str] = {}  # page -> the chat's day, for the guesses' `(since)`
        self.tagged: list = []
        self.done: list = []  # (page, sig, hash, ext): the `extract` rows to settle
        self.asks: list = []  # (page, kind, word, clause, day): the proposals to make
        self.qdone: list = []  # (page, sig, hash): the proposals rows to settle

    def take(self, path, sig: str, r: dict | None, q: dict | None) -> None:
        """Read one chat (unless the batch or the deadline is spent) and gather its results."""
        if self.out["chats"] >= self.batch or (
            self.until is not None and time.monotonic() >= self.until
        ):
            self.out["left"] += 1
            return
        try:
            note = self.vault.read("resource", path.stem)
        except VaultError as e:  # unreadable: tried again once the file changes
            self.led.put(PASS, path.stem, "failed", sig=sig, why=e, at=self.at)
            return
        self.out["chats"] += 1
        if is_private(note):  # never read: no hash, no turns
            self.led.put(PASS, note.id, "skip", sig=sig, why="private", at=self.at)
            self.out["skipped_private"] += 1
            return
        seen = _Seen(note, sig, chat_import._hash(note.body))
        facts_due = not _resig(self.led, PASS, seen, r, self.at)
        props_due = not _resig(self.led, proposals.PASS, seen, q, self.at, known=(proposals.EXT,))
        if facts_due or (props_due and _wants(r)):
            self._read(seen, facts_due=facts_due, props_due=props_due)

    def _read(self, seen: _Seen, *, facts_due: bool, props_due: bool) -> None:
        """Skip the chat with a reason, or take its tags (old chat) or its facts and proposals."""
        note = seen.note
        chat = sn.chat_of(note)
        if why := self._skip_why(note, chat):
            self.led.put(PASS, note.id, "skip", sig=seen.sig, hash=seen.h, why=why, at=self.at)
            self.out[f"skipped_{why}"] += 1
            return
        turns = proposals.user_turns(note, chat)
        if chat.last_day() < self.cut:
            self._old(seen, turns, facts_due)
            return
        props: list = []
        facts = fact_harvest.tier0(turns, props)
        day = chat.day if DAY.fullmatch(chat.day) else None
        if facts_due:
            self._facts(seen, facts, day)
        if props_due:
            self._proposals(seen, props, day)

    def _skip_why(self, note, chat) -> str | None:
        """Why this chat is left unread (the module docstring), None when it is read."""
        if chat is None:
            return "not_chat"
        return sn.skip_reason(note, chat, self.ctx, self.hidden, _NO_AGE) or (
            "attended" if note.id in self.attended else "copy" if note.id in self.copies else None
        )

    def _old(self, seen: _Seen, turns: list[str], facts_due: bool) -> None:
        """An older chat: its typed //tags only (one read while recent gets no proposal)."""
        if facts_due:
            self.tagged += _tags(seen.note.body, turns)
            self.done.append((seen.note.id, seen.sig, seen.h, EXT_TAGS))
        else:
            self.led.put(
                proposals.PASS,
                seen.note.id,
                "skip",
                sig=seen.sig,
                hash=seen.h,
                why="old",
                at=self.at,
            )

    def _facts(self, seen: _Seen, facts: list, day: str | None) -> None:
        """Take the chat's guesses, or hold the chat (`capped`) when they pass today's cap."""
        if len(facts) > self.left:
            self._cap(PASS, seen)
            self.out["capped"] += 1
            return
        self.left -= len(facts)
        self.found += [(seen.note.id, *f) for f in facts]
        if day:
            self.since[seen.note.id] = day
        self.out["facts"] += len(facts)
        self.done.append((seen.note.id, seen.sig, seen.h, EXT))

    def _proposals(self, seen: _Seen, props: list, day: str | None) -> None:
        """Take the chat's proposals, or hold the chat (`capped`) when they pass today's cap."""
        self.out["candidates"] += len(props)
        if len(props) > self.pleft:
            self._cap(proposals.PASS, seen)
            self.out["capped_proposals"] += 1
            return
        self.pleft -= len(props)
        self.asks += [(seen.note.id, kind, word, clause, day) for kind, word, clause in props]
        self.qdone.append((seen.note.id, seen.sig, seen.h))

    def _cap(self, pass_: str, seen: _Seen) -> None:
        """A `todo` row that waits RETRY_S before the chat is read again."""
        self.led.put(
            pass_,
            seen.note.id,
            "todo",
            sig=seen.sig,
            hash=seen.h,
            why="capped",
            retry_at=self.at + RETRY_S,
            at=self.at,
        )

    def save(self, guard) -> None:
        """Write what the tick gathered; `guard`: the lock held while the vault is written."""
        out, led, at = self.out, self.led, self.at
        if self.found:
            with guard or nullcontext():
                saved, _ = fact_harvest._save(
                    self.vault, self.found, producer=FACTS, stamp={"ext": EXT}, since=self.since
                )
            out.update(saved)
        if self.tagged:
            with guard or nullcontext():
                applied = tags.apply_in(
                    self.vault, self.tagged, forget_said=False, said=tags.SAID["import"]
                )
                out["tags"] += len(applied)
        for page, kind, word, clause, day in self.asks:
            made = proposals.make(self.vault, kind, clause, [page], word, day)
            out["proposed"] += made is not None
        for page, sig, h, ext in self.done:  # after the writes: a crash reads the chat again
            led.put(PASS, page, "done", sig=sig, hash=h, tier=0, ext=ext, at=at)
        for page, sig, h in self.qdone:
            led.put(proposals.PASS, page, "done", sig=sig, hash=h, tier=0, ext=proposals.EXT, at=at)
