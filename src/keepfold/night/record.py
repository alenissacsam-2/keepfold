"""How a night pass writes. Each write is a `kind: log` event in session `import`,
stamped `source: "night"` here (never from input), whose payload is `filed`, `linked` or
`proposed`; filing and linking go at most BATCH items an event. The event's key is
`night:<pass>:<sha1 of its sorted item keys>[:16]`.

Per item, in this order: (1) the keyed event, (2) the vault write, (3) the ledger row `done`.
A crash between steps is safe: the redo finds the key, gets the logged event back, and
`settle` writes only the items whose page still has the bytes the event saw (`was`). Each item
also holds `hash`, the page's bytes after the write, computed before it: while the page keeps
that hash nobody changed it since (keepfold.undo's "in effect"), and a page with any other hash
was changed by someone else, so its row turns `owner` and Keepfold leaves it alone."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from collections import Counter

from keepfold import topics
from keepfold.events import EventLog
from keepfold.index import _edge_targets, _target
from keepfold.night.ledger import TOKEN, Ledger
from keepfold.vault import (
    ID_RE,
    VaultError,
    _dump_fm,
    _load_fm,
    _newline,
    _split,
    _to_yaml,
    is_private,
)

log = logging.getLogger(__name__)

BATCH = 50
SESSION = "import"
SOURCE = "night"  # Keepfold's own night code is the only writer of this source


# ---- pages --------------------------------------------------------------------------------


def page_path(vault, page: str):
    """The file of a resource or note page."""
    return vault.path_for(topics.page_kind(vault, page), page)


def text_hash(text: str) -> str:
    """A short hash of page text, as the items keep it (`was`, `hash`)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def page_hash(vault, page: str) -> str | None:
    """The page's bytes, hashed; None when it is gone (or not a resource or note)."""
    try:
        return hashlib.sha256(page_path(vault, page).read_bytes()).hexdigest()[:16]
    except VaultError, OSError:
        return None


def page_text(vault, page: str) -> str:
    """The page's file text, as it is on disk."""
    return page_path(vault, page).read_bytes().decode("utf-8")


def hubs_of(vault, note) -> list[str]:
    """The page's topic hubs, as topics.place reads them."""
    return [
        t
        for t in dict.fromkeys(_edge_targets(note.fields.get("related") or []))
        if topics._hub_page(vault, t) is not None
    ]


def covers_of(note) -> list[str]:
    """The concept ids in the note's `covers`, once each."""
    return list(dict.fromkeys(_edge_targets(note.fields.get("covers") or [])))


def covers_change(add=(), drop=()):
    """A page change: `add` ids appended to `covers` (those not there yet), `drop` ids removed."""

    def change(text: str) -> str:
        parts = _split(text)
        if parts is None:
            raise VaultError("invalid_argument", "The page has no frontmatter.")
        head, fm, close, body = parts
        data = _load_fm(fm)
        cur = data.get("covers")
        items = [str(x) for x in (cur if isinstance(cur, list) else [cur] if cur else [])]
        have = set(_edge_targets(items))
        new = [x for x in items if _target(x) not in drop] + [
            f"[[{i}]]" for i in dict.fromkeys(add) if i not in have
        ]
        if new == items:
            return text
        data["covers"] = _to_yaml(new)
        return head + _dump_fm(data, _newline(text)) + close + body

    return change


def _conv_missing(vault, hub: str) -> bool:
    n = topics._hub_page(vault, hub)
    return n is not None and topics._find(n.body.splitlines(keepends=True), topics.CONV) is None


# ---- items --------------------------------------------------------------------------------


def filed_item(vault, page: str, hubs, how: str) -> dict | None:
    """The `filed` item placing `page` under `hubs`, or None when it is there already.
    Checks what topics.place checks first, so a logged item never fails its write."""
    hubs = list(dict.fromkeys(str(h) for h in hubs))
    kind = topics.page_kind(vault, page)
    note = vault.read(kind, page)
    tags = note.fields.get("tags")
    if is_private(note) or (isinstance(tags, list) and "topic" in tags):
        raise VaultError("invalid_argument", f"'{page}' is never filed: private, or a hub.")
    if len(hubs) > topics.MAX_HUBS or any(topics._hub_page(vault, h) is None for h in hubs):
        raise VaultError("invalid_argument", "Not topic hubs, or too many.")
    prev = hubs_of(vault, note)
    if prev == hubs:
        return None
    text = page_text(vault, page)
    after = topics._page_change(prev, hubs)(text)
    item = {
        "page": page,
        "hubs": hubs,
        "prev": prev,
        "how": how,
        "was": text_hash(text),
        "hash": text_hash(after),
    }
    if new := [h for h in hubs if h not in prev and _conv_missing(vault, h)]:
        item["new"] = new  # hubs whose conversation list this filing starts (Undo drops it)
    if "related" not in note.fields:
        item["had"] = False  # Undo drops the key again rather than leave `related: []`
    if cut := _insertion(_split(text)[3], _split(after)[3]):
        item["at"], item["ins"] = cut  # the Topics line and the blank lines placed with it
    return item


def _insertion(before: str, after: str) -> tuple[int, str] | None:
    """(offset, text) when `after` is `before` with one text inserted, else None."""
    n = len(after) - len(before)
    p = len(os.path.commonprefix([before, after]))
    return (p, after[p : p + n]) if n > 0 and after[:p] + after[p + n :] == before else None


def _drop_key(key: str):
    """A page change: an empty `key` list taken out of the front matter."""

    def change(text: str) -> str:
        head, fm, close, body = _split(text)
        data = _load_fm(fm)
        if key not in data or data[key]:
            return text
        data.pop(key)
        return head + _dump_fm(data, _newline(text)) + close + body

    return change


def unfile_change(now: list[str], hubs: list[str], it: dict):
    """An Undo's page change from hubs `now` back to `hubs` (the filing's prev): its exact
    inverse when the filing logged `at`/`ins` and `had`, else what topics.place would write."""

    def change(text: str) -> str:
        head, fm, close, body = _split(text)
        ins, at = it.get("ins"), it.get("at")
        if (
            not hubs
            and isinstance(ins, str)
            and isinstance(at, int)
            and body[at : at + len(ins)] == ins
        ):
            text = head + fm + close + body[:at] + body[at + len(ins) :]
        text = topics._page_change(now, hubs)(text)
        return _drop_key("related")(text) if it.get("had") is False else text

    return change


def linked_item(vault, page: str, ids) -> dict | None:
    """The `linked` item adding concept `ids` to `page`'s covers, or None when all are there."""
    ids = list(dict.fromkeys(str(i) for i in ids))
    if not all(ID_RE.fullmatch(i) for i in ids):
        raise VaultError("invalid_id", "IDs must match ^[a-z0-9][a-z0-9.-]{0,80}$.")
    note = vault.read(topics.page_kind(vault, page), page)
    if is_private(note):
        raise VaultError("invalid_argument", f"'{page}' is private.")
    prev = covers_of(note)
    add = [i for i in ids if i not in prev]
    if not add:
        return None
    text = page_text(vault, page)
    item = {
        "page": page,
        "add": add,
        "prev": prev,
        "op": "add",
        "was": text_hash(text),
        "hash": text_hash(covers_change(add)(text)),
    }
    if "covers" not in note.fields:
        item["had"] = False  # Undo drops the key again rather than leave `covers: []`
    return item


def uncover_change(it: dict):
    """An Undo's page change: its ids out of covers (and the key, when the linking added it)."""
    drop = covers_change(drop=it["add"])
    return (lambda t: _drop_key("covers")(drop(t))) if it.get("had") is False else drop


def apply_filed(vault, it: dict) -> None:
    """topics.place's writes, hubs first and the page last: the page's hash marks the item
    written, so a crash in between redoes the (idempotent) hub writes. An Undo's page change
    is `unfile_change`, and it drops a conversation list the filing started once it is empty."""
    page, hubs, prev = it["page"], it["hubs"], it["prev"]
    path = page_path(vault, page)
    note = vault.read(topics.page_kind(vault, page), page)
    line = topics.conv_line(
        page,
        str(note.fields.get("title") or page),
        topics.page_date(page, note.fields, note.body),
        topics.page_source(note.body),
    )
    undo = it.get("how") == "undo"
    for h in hubs:
        vault._mutate(vault.path_for("note", h), topics._hub_add(page, line))
    for h in prev:
        if h not in hubs:
            vault._mutate(vault.path_for("note", h), topics._hub_drop(page))
    for h in (it.get("new") or ()) if undo else ():
        vault._mutate(vault.path_for("note", h), _drop_empty_conv)
    vault._mutate(path, unfile_change(prev, hubs, it) if undo else topics._page_change(prev, hubs))


def apply_linked(vault, it: dict) -> None:
    """The write of a `linked` item: its ids into `covers`, or out of it for an undo."""
    change = uncover_change(it) if it.get("op") == "undo" else covers_change(it["add"])
    vault._mutate(page_path(vault, it["page"]), change)


def _drop_empty_conv(text: str) -> str:
    prefix, body = topics._parts(text)
    lines = body.splitlines(keepends=True)
    sec = topics._find(lines, topics.CONV)
    if sec is None or any(ln.strip() for ln in lines[sec[0] : sec[1]]):
        return text
    return prefix + topics._set_section(body, topics.CONV[0], [], _newline(text), alts=topics.CONV)


APPLY = {"filed": apply_filed, "linked": apply_linked}


# ---- events -------------------------------------------------------------------------------


def event_key(pass_: str, keys) -> str:
    """The key of a night event: the pass and a hash of the sorted item keys."""
    return f"night:{pass_}:" + hashlib.sha1("\n".join(sorted(keys)).encode()).hexdigest()[:16]


def _item_key(kind: str, it: dict) -> str:
    return f"{kind}:{it['page']}:{it['was']}"


def _apply_item(vault, ledger: Ledger, pass_: str, kind: str, it: dict) -> tuple[str | None, bool]:
    """Step 2 for one item, under the vault lock (one page write at a time): the write when the
    page still has the bytes the event saw. (the page's hash after it, whether the write failed)."""
    with vault.lock():
        now = page_hash(vault, it["page"])
        if now == it["was"] != it["hash"]:
            try:
                APPLY[kind](vault, it)
            except VaultError as e:  # a hub gone meanwhile: the rest of the batch goes on
                ledger.put(pass_, it["page"], "failed", why=e, at=time.time())
                return now, True
            now = page_hash(vault, it["page"])
            if now != it["hash"]:
                log.warning("a night %s write left an unexpected page", kind)
        return now, False


def settle(
    vault,
    ledger: Ledger,
    pass_: str,
    ev: dict,
    *,
    state: str = "done",
    ext: str | None = None,
    only=None,
) -> Counter:
    """Steps 2 and 3 for each item of the logged event `ev` (or its items on pages `only`):
    the write when the page still has the bytes the event saw, then the ledger row (`state`,
    or `owner` when someone else changed the page meanwhile). A redo writes nothing twice.
    Counts `done` and `changed` items."""
    kind, out = ev["payload"]["kind"], Counter()
    for it in ev["payload"]["items"]:
        if only is not None and it["page"] not in only:
            continue
        now, failed = _apply_item(vault, ledger, pass_, kind, it)
        if failed:
            out["failed"] += 1
            continue
        ok = now == it["hash"]
        ledger.put(
            pass_, it["page"], state if ok else "owner", hash=it["hash"], ext=ext, at=time.time()
        )
        out["done" if ok else "changed"] += 1
    return out


def log_items(
    vault,
    pass_: str,
    kind: str,
    items: list[dict],
    *,
    source: str = SOURCE,
    session: str = SESSION,
    key: str | None = None,
    extra: dict | None = None,
    now=None,
    log: EventLog | None = None,
) -> dict:
    """One keyed `log` event of `items` (its key from the items unless given): the logged event
    (the earlier one when the key exists, so a redo gets back what was logged). `log`: an
    EventLog a caller writing many events keeps, as each new one reads every key afresh."""
    if not TOKEN.fullmatch(pass_):
        raise ValueError("pass must be a type-name token")
    return (log or EventLog(vault)).append(
        session=session,
        kind="log",
        source=source,
        now=now,
        key=key or event_key(pass_, [_item_key(kind, it) for it in items]),
        fields={"payload": {"kind": kind, "items": items, **(extra or {})}},
    )


def _logged(vault, kind: str) -> tuple[dict, dict]:
    """Two maps (page, hash) -> the live night `kind` event whose item saw (`was`) or left
    (`hash`) the page with that hash: a redo finds its event there whatever the rest of its
    batch did."""
    evs = list(EventLog(vault).iter_events())
    voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
    was, left = {}, {}
    for e in evs:
        p = e.get("payload")
        if (
            e.get("source") == SOURCE
            and e.get("kind") == "log"
            and isinstance(p, dict)
            and p.get("kind") == kind
            and e.get("id") not in voided
        ):
            for it in p.get("items") or ():
                was[(it.get("page"), it.get("was"))] = e
                left[(it.get("page"), it.get("hash"))] = e
    return was, left


class _Writer:
    """One `_write` call: the batches of items it logs and settles, and the events a redo finds."""

    def __init__(self, vault, ledger: Ledger, pass_: str, kind: str, *, ext, now, by):
        self.vault, self.ledger, self.pass_, self.kind = vault, ledger, pass_, kind
        self.ext, self.now, self.by = ext, now, by
        self.was, self.left = _logged(vault, kind)

    def batch(self, make, pairs: list) -> Counter:
        """Settle the redo of the logged items, then log and settle the new ones."""
        items, redo = self._plan(make, pairs)
        out: Counter = Counter()
        for ev, pages in redo.values():  # logged before a crash: only steps 2 and 3
            out += settle(self.vault, self.ledger, self.pass_, ev, ext=self.ext, only=pages)
        if items:
            ev = log_items(
                self.vault,
                self.pass_,
                self.kind,
                items,
                extra={"ext": self.ext} if self.ext else None,
                now=self.now,
                **(self.by or {}),
            )
            out += settle(self.vault, self.ledger, self.pass_, ev, ext=self.ext)
        return out

    def _plan(self, make, pairs: list) -> tuple[list[dict], dict]:
        """(the new items, {event id: (event, pages)} to redo), the pages read as they are now."""
        items, redo = [], {}
        with self.vault.lock():  # reads only
            for page, x in pairs:
                h = page_hash(self.vault, page)
                # logged and not written yet; or written, with nothing new to do (its
                # ledger row may be missing): steps 2 and 3 of that event's item
                if (ev := self.was.get((page, h))) is None and (it := make(page, x)):
                    items.append(it)
                elif ev is not None or (ev := self.left.get((page, h))) is not None:
                    redo.setdefault(ev["id"], (ev, set()))[1].add(page)
        return items, redo


def _write(vault, pass_, kind, make, pairs, *, ext, ledger, now, by=None) -> Counter:
    own = ledger is None
    ledger = ledger or Ledger(vault)
    writer = _Writer(vault, ledger, pass_, kind, ext=ext, now=now, by=by)
    out: Counter = Counter()
    try:
        for i in range(0, len(pairs), BATCH):
            out += writer.batch(make, pairs[i : i + BATCH])
    finally:
        if own:
            ledger.close()
    return out


def file(
    vault,
    pass_: str,
    placements,
    *,
    how: str = "sure",
    ext: str | None = None,
    ledger: Ledger | None = None,
    now=None,
    by: dict | None = None,
) -> Counter:
    """File each (page id, hub ids) as pass `pass_`: `filed` events, then topics.place, then
    the ledger. Counts done and changed (left to the owner) items. `by`: {source, session} of
    a filing that is not the night's own (`keepfold topics attach`: the owner's command)."""
    return _write(
        vault,
        pass_,
        "filed",
        lambda p, h: filed_item(vault, p, h, how),
        list(placements),
        ext=ext,
        ledger=ledger,
        now=now,
        by=by,
    )


def link(
    vault, pass_: str, links, *, ext: str | None = None, ledger: Ledger | None = None, now=None
) -> Counter:
    """Add each (page id, concept ids) to the page's covers as pass `pass_`."""
    return _write(
        vault,
        pass_,
        "linked",
        lambda p, ids: linked_item(vault, p, ids),
        list(links),
        ext=ext,
        ledger=ledger,
        now=now,
    )


def propose(vault, pass_: str, proposal: dict, now=None) -> dict:
    """A `proposed` event (no vault write): `proposal` holds the card's fields, its `pid` the
    item key, so the same proposal is logged once."""
    pid = proposal.get("pid")
    if not isinstance(pid, str) or not pid:
        raise ValueError("a proposal needs its pid")
    if not TOKEN.fullmatch(pass_):
        raise ValueError("pass must be a type-name token")
    return EventLog(vault).append(
        session=SESSION,
        kind="log",
        source=SOURCE,
        now=now,
        key=event_key(pass_, [pid]),
        fields={"payload": {**proposal, "kind": "proposed"}},
    )
