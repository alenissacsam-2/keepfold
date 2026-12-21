"""Undo as a fold over events. The page is the state and the events are the history; Undo only
appends. A night pass's `filed` and `linked` items, an agent's guess about the learner, a retired
about-me line, a touch and a memory receipt each have an inverse here; callers are the CLI, the
app's Undo buttons and the night loop.

`in_effect(event, vault)` is the one helper: an event is in effect while it is not voided and
no hand edit overrode it. For a night `filed` or `linked` item that means the page still has the
hash of the latest live entry naming it (the night's own item, or an undo entry), the item is
not undone yet, and (filing) the page's hubs are still the item's or (linking) some added id is
still in its covers. Any other change to the page counts as a hand edit: Undo skips the item and
its ledger row turns `owner`.

The inverses:
- `filed`: an undo entry (`filed`, `how: undo`, hubs = prev), then topics.place's writes back
  to prev; the page comes back to its bytes (the Topics line with its blank lines, and a
  `related` key the filing added, go again: the item's `at`/`ins` and `had`);
- `linked`: an undo entry (`linked`, `op: undo`), then the added ids still in covers removed
  (and a `covers` key the linking added);
- a guess (a `change` writing an agent or exposed claim): the line goes to `## Not me`;
- a retired copy (a `change` with op retire): `claims.restore_from_past`;
- touch or taught: the event is voided.
A whole event is voided after its inverse writes; one item of an event (`page`) is not. A guess
or a retired copy first logs a keyed intent (`not_me` or `restore`, with the page hash the
inverse leaves), so a redo after a crash between the page edit and the void appends the void.
Nothing needs git, and pages in archive/chats/ undo like any other.

A memory receipt (keepfold.receipts) is undone by `undo_receipt`: the same inverses for its
night events, any about-me line rejected, a page it added deleted while unchanged, a saved chat
voided for good, any other logged entry voided.

An undone or hand-changed item's ledger row is `owner`. A night pass must skip ledger `owner`
rows before it files, links or proposes for that page again; record.py does not check (a page
whose hash no longer matches any logged item is new work to it)."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import UTC, date, datetime, timedelta

from keepfold import claims
from keepfold.events import EventLog, local_day, parse_ts, void_event
from keepfold.night import record
from keepfold.night.ledger import KIND_PASS, Ledger
from keepfold.vault import VaultError

ITEM_KINDS = ("filed", "linked")
SESSION, SOURCE = "cli", "self"  # an Undo is the owner's own act
REASON = "night undo"
NIGHT_FACTS = "night_facts"  # night.extract.FACTS (its imports are heavy)


def _payload(e: dict) -> dict:
    p = e.get("payload")
    return p if isinstance(p, dict) else {}


def items(e: dict) -> list[dict]:
    """A `filed` or `linked` log event's items (each with a page id), else []."""
    p = _payload(e)
    if e.get("kind") != "log" or p.get("kind") not in ITEM_KINDS:
        return []
    return [
        it
        for it in p.get("items") or ()
        if isinstance(it, dict) and isinstance(it.get("page"), str)
    ]


def _is_undo(it: dict) -> bool:
    return it.get("how") == "undo" or it.get("op") == "undo"


def _pass(e: dict) -> str:
    k = e.get("key")
    if isinstance(k, str) and k.startswith("night:"):
        return k.split(":")[1]
    return KIND_PASS[_payload(e)["kind"]]


def _change(e: dict) -> dict:
    c = _payload(e).get("change") if e.get("kind") == "change" else None
    return c if isinstance(c, dict) else {}


def _claims(c: dict) -> list[str]:
    cl = c.get("claim")
    return [x for x in (cl if isinstance(cl, list) else [cl]) if isinstance(x, str)]


def _guess(e: dict) -> bool:
    c = _change(e)
    return (
        c.get("kind") == "me"
        and c.get("tier") in ("agent", "exposed")
        and c.get("op") != "retire"
        and bool(_claims(c))
    )


def _retire(e: dict) -> bool:
    c = _change(e)
    return c.get("kind") == "me" and c.get("op") == "retire" and bool(_claims(c))


def _learning(e: dict) -> bool:
    return e.get("kind") == "taught" or (
        e.get("kind") == "log" and _payload(e).get("kind") in ("touch", "taught")
    )


def _chat_card_answer(e: dict) -> bool:
    """The owner's click on an unsorted-chats card (night.cards.answer's `decide` or `dismiss`)."""
    c = _change(e)
    return c.get("id") == "chats" and c.get("tool") in ("decide", "dismiss")


def _only_undo_items(e: dict) -> bool:
    """The event has items and every one is an undo entry (nothing of the night's own left)."""
    its = items(e)
    return bool(its) and all(_is_undo(it) for it in its)


def _void(log: EventLog, event_id: str, now: datetime) -> None:
    void_event(log, session=SESSION, event_id=event_id, reason=REASON, source=SOURCE, now=now)


class Fold:
    """The fold over one read of the log: voids, each page's latest entry hash, undone items."""

    def __init__(self, vault, events=None):
        self.vault = vault
        self.events = list(EventLog(vault).iter_events() if events is None else events)
        self.by_id = {e.get("id"): e for e in self.events}
        self.voided = {e.get("ref") for e in self.events if e.get("kind") == "void"}
        self.expect: dict[str, str] = {}  # page -> the hash its latest live entry left
        self.undone: set[tuple[str, str]] = set()  # (event id, page) an undo entry reversed
        self.started: set[str] = set()  # hubs whose conversation list a night filing started
        self.bare: set[tuple[str, str]] = set()  # (kind, page): a night item added the key
        for e in self.events:
            if its := items(e):
                self._index(e, its)
        self._tiers = None
        self._claim_rows = None

    def _index(self, e: dict, its: list[dict]) -> None:
        """Record what the items of one `filed` or `linked` event say about their pages."""
        for it in its:
            if not _is_undo(it):
                self.started.update(it.get("new") or ())
                if it.get("had") is False:
                    self.bare.add((_payload(e)["kind"], it["page"]))
        if e.get("id") in self.voided:
            return
        for it in its:
            if isinstance(it.get("hash"), str):
                self.expect[it["page"]] = it["hash"]
            if _is_undo(it) and isinstance(it.get("of"), str):
                self.undone.add((it["of"], it["page"]))

    def live(self, e: dict) -> bool:
        """The event is no void and nobody voided it."""
        return e.get("kind") != "void" and e.get("id") not in self.voided

    def item_in_effect(self, e: dict, it: dict) -> bool:
        """The item of a `filed` or `linked` event still stands: not undone, and the page is as
        the item left it."""
        page = it["page"]
        if (
            not self.live(e)
            or _is_undo(it)
            or (e.get("id"), page) in self.undone
            or record.page_hash(self.vault, page) != self.expect.get(page)
        ):
            return False
        try:
            note = self.vault.read(record.topics.page_kind(self.vault, page), page)
        except VaultError:
            return False
        if _payload(e)["kind"] == "filed":
            return record.hubs_of(self.vault, note) == it.get("hubs")
        return bool(set(it.get("add") or ()) & set(record.covers_of(note)))

    def live_items(self, e: dict) -> list[dict]:
        """The items of event `e` that are in effect."""
        return [it for it in items(e) if self.item_in_effect(e, it)]

    def _rows(self) -> dict:
        if self._tiers is None:
            self._tiers = {(r["page"], r["id"]): r for r in claims.tiers(self.vault, self.events)}
        return self._tiers

    def claim_rows(self) -> dict:
        """Every claim line by (page, id), read once per Fold (an import batch has one event per
        line, and dropping one line leaves another's status alone)."""
        if self._claim_rows is None:
            self._claim_rows = {(r["page"], r["id"]): r for r in claims.rows(self.vault)}
        return self._claim_rows

    def in_effect(self, e: dict) -> bool:
        """The event is in effect (module docstring): not voided, not overridden by a hand edit."""
        if not self.live(e):
            return False
        if _payload(e).get("kind") in ITEM_KINDS and e.get("kind") == "log":
            return bool(self.live_items(e))
        if _guess(e):
            c = _change(e)
            return any(
                self._rows().get((c.get("id"), cid), {}).get("tier") in ("agent", "exposed")
                for cid in _claims(c)
            )
        if _retire(e):
            c = _change(e)
            return any(_restorable(self.vault, c.get("id"), cid) for cid in _claims(c))
        return True


def in_effect(event: dict, vault, events=None) -> bool:
    """True while `event` is not voided and not overridden by a hand edit (module docstring)."""
    return Fold(vault, events).in_effect(event)


def _restorable(vault, page, cid: str) -> bool:
    try:
        text = vault.path_for("me", page).read_bytes().decode("utf-8")
    except VaultError, OSError, UnicodeDecodeError:
        return False
    return _restorable_in(page, text, cid)


def _restorable_in(page: str, text: str, cid: str) -> bool:
    """The retired line is still in `## Past`, and no live line has its id or its words."""
    rows = claims.parse(page, text)
    past = next((r for r in rows if r["id"] == cid and r["status"] == "past"), None)
    return past is not None and not any(
        r["status"] == "live"
        and (
            r["id"] == cid
            or claims.norm(claims.bare(r["text"])) == claims.norm(claims.bare(past["text"]))
        )
        for r in rows
    )


# ---- inverses -----------------------------------------------------------------------------


def _inverse(vault, fold: Fold, e: dict, it: dict) -> dict:
    """The undo entry's item for `it` (in effect), as the page is now. `new`: the hubs it leaves
    whose conversation list a night filing started (one emptied by this Undo goes)."""
    page = it["page"]
    note = vault.read(record.topics.page_kind(vault, page), page)
    text = record.page_text(vault, page)
    base = {"page": page, "of": e["id"], "was": record.text_hash(text)}
    keep = {k: it[k] for k in ("at", "ins") if k in it}  # what the exact inverse needs
    if (_payload(e)["kind"], page) in fold.bare:  # a night item added the key: Undo drops it
        keep["had"] = False
    if _payload(e)["kind"] == "filed":
        now, prev = record.hubs_of(vault, note), list(it.get("prev") or [])
        out = {"hubs": prev, "prev": now, "how": "undo", **base, **keep}
        out["hash"] = record.text_hash(record.unfile_change(now, prev, out)(text))
        if new := [h for h in now if h not in prev and h in fold.started]:
            out["new"] = new
        return out
    add = [i for i in it.get("add") or () if i in record.covers_of(note)]
    out = {"add": add, "prev": record.covers_of(note), "op": "undo", **base, **keep}
    out["hash"] = record.text_hash(record.uncover_change(out)(text))
    return out


def _undo_items(
    vault, fold: Fold, e: dict, page: str | None, *, ledger: Ledger, now: datetime
) -> Counter:
    """Undo the items of a `filed` or `linked` event (those of `page` only, when given); counts
    items undone and items left to the owner."""
    pass_ = _pass(e)
    mine = [it for it in items(e) if page is None or it["page"] == page]
    key = record.event_key(pass_, [f"undo:{e['id']}:{page or ''}"])
    out: Counter = Counter()
    logged = next((x for x in fold.events if x.get("key") == key), None)
    if logged is None:
        with vault.lock():  # reads only: the inverse items as the pages are now
            inv = [_inverse(vault, fold, e, it) for it in mine if fold.item_in_effect(e, it)]
        if inv:
            logged = record.log_items(
                vault,
                pass_,
                _payload(e)["kind"],
                inv,
                source=SOURCE,
                session=SESSION,
                key=key,
                now=now,
            )
    if logged is not None:  # a redo after a crash settles what was logged
        n = record.settle(vault, ledger, pass_, logged, state="owner")
        out["undone"] += n["done"]
        out["kept"] += n["changed"]
        done = {it["page"] for it in logged["payload"]["items"]}
    else:
        done = set()
    for it in mine:  # an item not undone here is the owner's: hand edits win
        if it["page"] not in done and (e["id"], it["page"]) not in fold.undone:
            ledger.put(pass_, it["page"], "owner")
            out["kept"] += 1
    return out


def _claim_change(page: str, cids: list[str], guess: bool, day: str, drop: bool = False):
    """The page change undoing a guess (its lines to `## Not me`, dated `day`; with `drop` the
    lines go outright, in any section) or a retirement (its lines back from `## Past`)."""

    def edit(t: str) -> str:
        for cid in cids:
            if guess and drop:
                t = claims.drop(t, page, cid)[0]
            elif guess:
                r = next(
                    (r for r in claims.parse(page, t) if r["id"] == cid and r["status"] == "live"),
                    None,
                )
                if r is not None:
                    t = claims.add_not_me(claims.drop(t, page, cid)[0], claims.bare(r["text"]), day)
            elif _restorable_in(page, t, cid):
                t = claims.restore_from_past(t, page, cid, None)
        return t

    return edit


def _drop_in_effect(fold: Fold, e: dict) -> bool:
    """`claims_as="drop"`: the batch's line is still its own to take away: in `## Past`
    (an import's retired line, which has no tier any more), or live and still a guess."""
    c = _change(e)
    rows = fold.claim_rows()
    return fold.live(e) and any(
        (r := rows.get((c.get("id"), cid))) is not None
        and (
            r["status"] == "past"
            or fold._rows().get((c.get("id"), cid), {}).get("tier") in ("agent", "exposed")
        )
        for cid in _claims(c)
    )


def _undo_claim(
    vault, fold: Fold, e: dict, log: EventLog, *, now: datetime, drop: bool = False
) -> Counter:
    """A written line's (a guess, or on a receipt any line) or a retirement's Undo: the line to
    `## Not me`, or back from `## Past`. A keyed intent holding the page hash the inverse
    leaves, the page edit, then the void. A redo whose page already shows the inverse only
    appends the missing void. `drop`: the line of a written claim goes outright (no `## Not me`
    line: undoing an import is not saying the line is false)."""
    c, out = _change(e), Counter()
    page, cids, guess = c["id"], _claims(c), not _retire(e)  # a line written goes to Not me
    drop = drop and guess
    path, key = vault.path_for("me", page), f"undo:{e['id']}"

    def in_effect() -> bool:
        return _drop_in_effect(fold, e) if drop else fold.in_effect(e)

    with vault.lock():
        intent = next((x for x in fold.events if x.get("key") == key), None)
        if intent is None:
            if not in_effect():  # the owner confirmed it, or edited the line: leave it
                out["kept"] += 1
                return out
            day = local_day(now)
            after = _claim_change(page, cids, guess, day, drop)(path.read_bytes().decode("utf-8"))
            intent = log.append(
                session=SESSION,
                kind="log",
                source=SOURCE,
                key=key,
                now=now,
                fields={
                    "payload": {
                        "kind": "not_me" if guess else "restore",
                        "of": e["id"],
                        "page": page,
                        "day": day,
                        "hash": record.text_hash(after),
                        **({"drop": True} if drop else {}),
                    }
                },
            )
        p = intent["payload"]
        if record.text_hash(path.read_bytes().decode("utf-8")) != p["hash"]:
            if not in_effect():  # changed since the intent: left as the owner made it
                out["kept"] += 1
                return out
            vault._mutate(path, _claim_change(page, cids, guess, p["day"], drop))
    _void(log, e["id"], now)
    out["undone"] += 1
    return out


def undo_event(
    vault,
    event_id: str,
    page: str | None = None,
    *,
    events=None,
    ledger: Ledger | None = None,
    now: datetime | None = None,
) -> Counter:
    """Undo one event, or with `page` one item of a `filed` or `linked` event. Counts undone
    items and kept ones (changed since, so left as the owner made them). A second Undo does
    nothing."""
    now = now or datetime.now(UTC)
    fold = Fold(vault, events)
    e = fold.by_id.get(event_id)
    if e is None:
        raise VaultError("unknown_id", f"No event '{event_id}' in the log.")
    out: Counter = Counter()
    if not fold.live(e) or _payload(e).get("kind") == "proposed" or _only_undo_items(e):
        return out  # gone already, or a proposal (dismissed on Review), or an Undo (stays)
    log = EventLog(vault)
    if items(e):
        own = ledger is None
        ledger = ledger or Ledger(vault)
        try:
            out += _undo_items(vault, fold, e, page, ledger=ledger, now=now)
        finally:
            if own:
                ledger.close()
        if page is None:
            _void(log, event_id, now)
        return out
    if page is not None:
        raise VaultError("invalid_argument", "Only a filing or a linking is undone per page.")
    if _guess(e) or _retire(e):
        return _undo_claim(vault, fold, e, log, now=now)
    if not _learning(e):
        return out  # not an action Undo knows
    _void(log, event_id, now)
    out["undone"] += 1
    return out


def last_night(now: datetime, tz=None) -> str:
    """ "Last night" is the Keepfold day before `now`'s."""
    return (date.fromisoformat(local_day(now, tz)) - timedelta(days=1)).isoformat()


def _night(e: dict) -> bool:
    """A night event: the night's own source, or a guess its extract pass saved through
    fact_harvest's session (a `change` stamped with its producer; the letter counts those too)."""
    return e.get("source") == record.SOURCE or _change(e).get("producer") == NIGHT_FACTS


def night_events(events, day: str) -> list[dict]:
    """Day `day`'s live night events, newest first. The `edges` events (the typed links' history)
    and the `contradiction` flags are bookkeeping, not an action: never listed, so never undone."""
    evs = list(events)
    voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
    return [
        e
        for e in reversed(evs)
        if _night(e)
        and e.get("day") == day
        and e.get("kind") != "void"
        and e.get("id") not in voided
        and _payload(e).get("kind") not in ("edges", "contradiction")
    ]


def _approved(e: dict) -> bool:
    """A write an approved proposal made: "Undo last night" never takes those."""
    return bool(_payload(e).get("pid") or _change(e).get("pid")) or any(
        it.get("how") == "proposal" for it in items(e)
    )


def undo_night(vault, day: str | None = None, *, now: datetime | None = None) -> Counter:
    """ "Undo last night": day `day`'s (default: last night's) night (a) actions, newest first."""
    now = now or datetime.now(UTC)
    day = day or last_night(now)
    out: Counter = Counter()
    ledger = Ledger(vault)
    try:
        for e in night_events(EventLog(vault).iter_events(), day):
            if not _approved(e):
                out += undo_event(vault, e["id"], ledger=ledger, now=now)
    finally:
        ledger.close()
    return out


def from_page(vault, page: str, events=None) -> list[dict]:
    """ "From this chat": the night's filing and linking items naming `page`, newest first;
    ids, days and states only."""
    fold = Fold(vault, events)
    out = []
    for e in reversed(fold.events):
        if e.get("source") != record.SOURCE or not fold.live(e):
            continue
        for it in items(e):
            if it["page"] == page:
                row = {
                    "event": e["id"],
                    "day": e.get("day"),
                    "ts": e.get("ts"),
                    "kind": _payload(e)["kind"],
                    "in_effect": fold.item_in_effect(e, it),
                }
                row.update({k: it[k] for k in ("hubs", "add", "how") if k in it})
                out.append(row)
    return out


# ---- receipts -----------------------------------------------------------------------------

BOOK = ("open", "close", "resume", "void", "remap")  # session bookkeeping: no Undo


def own(e: dict) -> bool:
    """An entry an Undo wrote (a claim Undo's keyed intent, a night undo entry): never a write
    of its own on a receipt."""
    k = e.get("key")
    return (isinstance(k, str) and k.startswith("undo:")) or _only_undo_items(e)


def _claimed(e: dict) -> bool:
    """A change that wrote about-me lines (a guess or the owner's own), not a retirement."""
    c = _change(e)
    return c.get("kind") == "me" and c.get("op") != "retire" and bool(_claims(c))


def _added(e: dict) -> bool:
    """A change that made a new page (not an inbox line, not an adopted catalog entry)."""
    c = _change(e)
    return (
        _payload(e).get("note") == "added"
        and c.get("op") == "create"
        and c.get("kind") != "me"
        and c.get("note_type") != "fleeting"
        and isinstance(c.get("id"), str)
        and isinstance(c.get("kind"), str)
    )


def _held(e: dict) -> bool:
    """A change that put an about-me line in the inbox to wait for a yes (`propose`)."""
    c = _change(e)
    return c.get("kind") == "me" and c.get("tool") == "propose" and isinstance(c.get("hash"), str)


# the marker is the dated one at the end: line text may itself hold "(proposed " (untrusted)
_HELD_LINE = re.compile(r"^- [^:\n]+: (.*?)\s*\(proposed \d{4}-\d{2}-\d{2}, me/[^)\s]+\)\s*$")


HELD_HEADING = "## About me (unconfirmed)"


def _is_held_line(line: str, page: str, mark: str) -> bool:
    """`line` is the waiting line for `page` whose text hashes to `mark`."""
    from keepfold import review

    return bool(
        (m := _HELD_LINE.match(line))
        and f"me/{page})" in line
        and review.text_hash(m.group(1)) == mark
    )


def _without_held_line(text: str, page: str, mark: str) -> tuple[list[str], bool]:
    """`text`'s lines (kept ends) without the first waiting line `_is_held_line` finds under the
    unconfirmed heading; and whether one went."""
    keep, on, done = [], False, False
    for line in text.splitlines(keepends=True):
        s = line.rstrip("\r\n")
        if s.startswith("#"):
            on = s.strip() == HELD_HEADING
        elif on and not done and _is_held_line(s, page, mark):
            done = True
            continue
        keep.append(line)
    return keep, done


def _drop_empty_heading(keep: list[str]) -> None:
    """Remove the unconfirmed heading from `keep` (in place), with the blank line before it,
    when its last line has gone."""
    at = next((i for i, x in enumerate(keep) if x.strip() == HELD_HEADING), None)
    if at is None:
        return
    end = next((j for j in range(at + 1, len(keep)) if keep[j].startswith("#")), len(keep))
    if not any(x.strip() for x in keep[at + 1 : end]):
        lo = at - 1 if at and not keep[at - 1].strip() else at
        keep[lo:end] = []


def _undo_held(vault, e: dict, log: EventLog, now: datetime) -> Counter:
    """`claims_as="drop"`: the waiting line a `propose` change put in inbox.md (found by the hash
    the change holds, never by text) goes, then the void. Nothing waiting any more (decided or
    dismissed meanwhile) only appends the void."""
    c, out = _change(e), Counter()
    page, mark = c.get("id"), c["hash"]

    def edit(text: str) -> str:
        # Each run starts fresh: `update_text` reruns `edit` on the reread page after an
        # outside edit, and that page still holds the line.
        keep, gone = _without_held_line(text, page, mark)
        if gone:  # the heading `_propose` added goes with its last line
            _drop_empty_heading(keep)
        return "".join(keep)

    vault.update_text(vault.root / "inbox.md", edit)  # a failure reaches the caller: no void
    _void(log, e["id"], now)
    out["undone"] += 1
    return out


def _chat_saved(e: dict) -> bool:
    return e.get("kind") == "log" and _payload(e).get("kind") == "chat_saved"


def _names(e: dict) -> tuple | None:
    c = _change(e)
    return (c.get("kind"), c.get("id")) if c else None


def file_hash(path) -> str | None:
    """A page file's bytes, hashed as `night.record.page_hash` does; None when unreadable."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def _drop_page(vault, fold: Fold, e: dict, mine: set[str]) -> bool:
    """Delete the page `e` added while nothing changed it since this receipt: the latest live
    event naming it is the receipt's own, and the file is no newer than that event. False (kept)
    otherwise; True when it is gone already."""
    kind, nid = _names(e)
    try:
        path = vault.path_for(kind, nid)
    except VaultError:
        return False
    last = max(
        (x for x in fold.events if fold.live(x) and _names(x) == (kind, nid)),
        key=lambda x: (x.get("ts") or "", x.get("id") or ""),
    )
    if last.get("id") not in mine:
        return False
    try:
        st = path.stat()
    except OSError:
        return True
    mark = _change(last).get("hash")
    if isinstance(mark, str):  # the add change stamped the page's bytes (memwrite)
        if file_hash(path) != mark:
            return False
    # shortcut: an add change without a hash leaves the file time (an event's `ts` is whole
    # seconds and the page is written before its event), blind to an edit in that same second;
    # upgrade each add path to stamp the hash
    elif st.st_mtime_ns >= (parse_ts(last["ts"]).timestamp() + 1) * 1_000_000_000:
        return False
    vault.remove(path)
    return True


def _drop_chat(vault, fold: Fold, e: dict) -> bool:
    """A chat_saved: its page deleted while its body still has the saved hash. An update of a
    chat saved earlier keeps the page (the void alone stops further imports). False: kept."""
    from keepfold.chat_import import _hash

    p = _payload(e)
    earlier = any(
        _chat_saved(x)
        and fold.live(x)
        and x.get("id") != e.get("id")
        and (_payload(x).get("source"), _payload(x).get("chat_id"))
        == (p.get("source"), p.get("chat_id"))
        for x in fold.events
    )
    pages = [x for x in p.get("pages") or () if isinstance(x, str)]
    if earlier or not pages:
        return True
    found = []
    for pid in pages:
        try:
            path = record.page_path(vault, pid)
            body = vault.read_path(path).body
        except VaultError:
            continue  # gone already
        if _hash(body) != p.get("hash"):
            return False  # the owner edited it: the page and the import stay
        found.append(path)
    for path in found:
        vault.remove(path)
    return True


def _concepts(e: dict) -> set[str]:
    out = {
        o.split(":", 1)[1]
        for o in (e.get("object"), *(e.get("also") or ()))
        if isinstance(o, str) and o.startswith("concept:")
    }
    c = _payload(e).get("concept")
    return out | ({c} if isinstance(c, str) else set())


def _restamp(vault, concepts: set[str], now: datetime) -> None:
    """The tool-owned props of the concepts a voided event named, folded again; only on pages
    that carry them already (a session close stamps them)."""
    if not concepts:
        return
    from keepfold import planner

    states, _ = planner.current_states(vault, local_day(now))
    for c in sorted(concepts):
        try:
            if "keepfold_status" not in vault.read("concept", c).fields:
                continue
        except VaultError:
            continue
        st = states.get(c)
        vault.set_tool_props(
            "concept", c, st.state if st else "not_started", st.next_due if st else None
        )


class _ReceiptUndo:
    """One `undo_receipt` run: the log fold, the counts, and what waits for the end (the page
    adds that went, the edits that follow them, the concepts to fold again)."""

    def __init__(self, vault, event_ids, now: datetime, drop: bool):
        self.vault, self.now, self.drop = vault, now, drop
        self.fold = Fold(vault)
        self.mine = {i for i in event_ids if i in self.fold.by_id}
        self.log = EventLog(vault)
        self.out: Counter = Counter()
        self.gone: set = set()
        self.later: list[dict] = []
        self.touched: set[str] = set()

    def events(self) -> list[dict]:
        """The receipt's events, newest first."""
        return sorted(
            (self.fold.by_id[i] for i in self.mine),
            key=lambda x: (x.get("ts") or "", x["id"]),
            reverse=True,
        )

    def void(self, e: dict) -> None:
        _void(self.log, e["id"], self.now)
        self.out["undone"] += 1
        self.touched.update(_concepts(e))

    def keep_or_void(self, e: dict, removed: bool) -> None:
        """Void `e` when its page went, else count it kept."""
        if removed:
            self.void(e)
        else:
            self.out["kept"] += 1

    def undo_one(self, e: dict) -> None:
        if self.fold.live(e) and not own(e) and e.get("kind") not in BOOK:
            self._dispatch(e)

    def _dispatch(self, e: dict) -> None:
        if _night(e) or items(e):  # a filing or linking (the night's, or an approved card's)
            self.out += undo_event(self.vault, e["id"], now=self.now)
        elif _claimed(e) or _retire(e):
            self.out += _undo_claim(
                self.vault, self.fold, e, self.log, now=self.now, drop=self.drop
            )
        elif self.drop and _held(e):
            self.out += _undo_held(self.vault, e, self.log, self.now)
        else:
            self._undo_written(e)

    def _undo_written(self, e: dict) -> None:
        """A page add, a saved chat, an edit or any other logged entry."""
        if _added(e):
            removed = _drop_page(self.vault, self.fold, e, self.mine)
            if removed:
                self.gone.add(_names(e))
            self.keep_or_void(e, removed)
        elif _chat_saved(e):
            self.keep_or_void(e, _drop_chat(self.vault, self.fold, e))
        elif _chat_card_answer(e):
            self.void(e)  # the answer goes, so the card (its chats unfiled again) asks again
        elif e.get("kind") == "change":
            self.later.append(e)  # an edit: undone only with the page this receipt added
        else:
            self.void(e)

    def finish(self) -> None:
        """The edits of a page that went go with it; fold the touched concepts again."""
        for e in self.later:
            self.keep_or_void(e, _names(e) in self.gone)
        _restamp(self.vault, self.touched, self.now)


def undo_receipt(
    vault, event_ids, *, now: datetime | None = None, claims_as: str = "not_me"
) -> Counter:
    """Undo one receipt (keepfold.receipts): its events, newest first. A night event goes through
    `undo_event`; an about-me line is rejected (`## Not me`) and a retired one restored; a page
    the receipt added is deleted while unchanged since; a saved chat is voided, its page deleted
    while unchanged, and never imported again (chat_import's ledger skips a voided chat_saved);
    any other logged entry is voided. An edit of a page the receipt did not add is kept
    (counted), as is anything changed since. A second Undo finds nothing left to do.
    `claims_as="drop"` (an import's batch): a written line goes outright, from any section, and
    a waiting line leaves the inbox; no `## Not me` line is written, so the same true fact can
    come in again."""
    run = _ReceiptUndo(vault, event_ids, now or datetime.now(UTC), claims_as == "drop")
    for e in run.events():
        run.undo_one(e)
    run.finish()
    return run.out
