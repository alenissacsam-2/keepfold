"""The forget entry points: `forget` (a page or a claim line), `batch` (many pages as one
forget), `claim`, `run_due` (the //forget lines tags queued) and `browse` (every browse
store). Each runs under `_flow`, which marks the ledger events pending until the sweep ends."""

from __future__ import annotations

import functools
import math
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from keepfold import cachedir, derived, index_store, prefetch, seams, tombstone
from keepfold.vault import Vault, VaultError, invalid

from . import chat_stores, matching, receipt, resweep, scope, scrub, stores, sweep

__all__ = (
    "_flow",
    "forget",
    "page",
    "batch",
    "_pages",
    "claim",
    "due",
    "waiting",
    "retire_of",
    "run_due",
    "browse",
    "dry_run",
)


def _flow(fn):
    """A forget that runs in this process: the ledger events it writes are `tombstone.PENDING`
    until its sweep ends (`_finish` marks them applied). One that stops half way drops them, so
    the periodic pass (`reapply_due`) finishes it. The index store is opened (no file made) first,
    so every page this forget writes or removes marks itself for the store's next sync."""

    @functools.wraps(fn)
    def run(vault, *args, **kw):
        tombstone.PENDING.pop(vault.root, None)
        index_store.IndexStore.open(vault)
        prefetch.clear(vault.root)  # The brain's kept results go before the first write
        try:
            return fn(vault, *args, **kw)
        except BaseException:
            tombstone.PENDING.pop(vault.root, None)
            raise
        finally:
            prefetch.clear(vault.root)  # ... and whatever was computed while it ran

    return run


def forget(vault: Vault, id: str, also: tuple[str, ...] = ()) -> dict:
    """Forget a claim line (`me/<page>^c-…` or `^c-…`) or a page (`people/<slug>`, a page id,
    `<folder>/<id>`). `also`: more text to sweep (a //forget's own words). The receipt."""
    if m := scope.CLAIM_RE.match(id.strip()):
        return claim(vault, m["page"], m["id"], also)
    return page(vault, id, also)


@_flow
def page(vault: Vault, id: str, also: tuple[str, ...] = ()) -> dict:
    """Forget one page: a batch of one. The receipt."""
    return _pages(vault, [id], also)


@_flow
def batch(vault: Vault, ids, also: tuple[str, ...] = ()) -> dict:
    """Forget many pages (page ids, `<folder>/<id>`, `people/<slug>`; no claim lines) as one
    forget: every page removed, then one sweep of the stores, one scrub of the index, one pass of
    ledger, receipt and rules writes. Each store is as clean when it returns as after the same
    pages forgotten one by one; only the passes that cost a rewrite of a whole store (the index's
    phonetic tables, the events) are paid once. Every id is looked up before anything is
    removed, so an unknown one stops the call with the vault untouched. One receipt."""
    ids = list(dict.fromkeys(str(i).strip() for i in ids))
    if not ids:
        raise invalid("No pages to forget.")
    if any(scope.CLAIM_RE.match(i) for i in ids):
        raise invalid("forget.batch takes pages; forget a claim line with forget.forget.")
    return _pages(vault, ids, also)


def _gather(
    vault: Vault, found: dict[Path, str], notes: dict, known: set[str], also
) -> scope.Forgotten:
    """What the pages `found` (path -> kind, `notes` their parsed pages) hold that a forget
    sweeps: their titles, people's names, link forms, the hashes an import must not bring back,
    the names in their bodies (unless a chat page: its own chat goes whole), their chats and raw
    files."""
    chats_of = scope._chat_ledgers(vault, {n.id for n in notes.values()})  # one pass over the log
    target = scope.Forgotten(texts=set(also), known=known)
    for path, kind in found.items():
        note, rel = notes[path], path.relative_to(vault.root).as_posix()
        title, own_chats = str(note.fields.get("title") or ""), chats_of[note.id]
        target.texts.add(title)
        if kind == "person":
            target.names.add(title)
        target.refs[rel.removesuffix(".md")] = kind  # people/<slug> for a person
        target.hashes |= {
            *scope._page_hashes(note, own_chats),
            tombstone.page_entry(rel),
            tombstone.id_entry(note.id),
        }
        if not own_chats:  # its names, from chats too; a chat page's own chat goes whole
            target.more += [str(note.fields.get("summary") or ""), note.body]
        target.chats.update({(c.get("source"), c.get("chat_id")): c for c in own_chats})
        target.paths.append(rel)
        if (raw := str(note.fields.get("source") or "")).startswith("raw/"):
            target.raws.append(raw)
    return target


def _read(vault: Vault, path: Path, kind: str):
    """The page at `path`; a symlinked page is read through its link, wherever it points."""
    return vault._parse(path, kind) if path.is_symlink() else vault.read_path(path)


def _link_notes(vault: Vault, found: dict[Path, str]) -> list[str]:
    """For the receipt's `left`: each symlinked page's link is gone, the file it pointed to is
    not touched and may still hold the text."""
    return [
        f"{p.relative_to(vault.root).as_posix()} was a link to {p.resolve()}: the link is gone, "
        "the file it pointed to is yours and was left as it was; it may still hold the text."
        for p in found
        if p.is_symlink()
    ]


def _flag_derived(vault: Vault, gone: set[str], plan: list | None = None) -> list[str]:
    """The derived items (about-me lines from a chat, rollups) that rest on a source in `gone`,
    flagged for the owner's review (`keepfold.derived`); their ids. A dry run only lists them."""
    if plan is not None:
        found = derived.orphans(vault, gone)
        scrub._would(plan, "derived items flagged", None, len(found))
        return [o["item"] for o in found]
    return derived.flag(vault, derived.orphans(vault, gone))


def _remove_pages(
    vault: Vault, found: dict[Path, str], notes: dict, plan: list | None = None
) -> dict:
    """The pages deleted, a person's voice samples and drafts with them, and a person's links
    dropped from the hub. Counts. A dry run lists them and deletes nothing."""
    from keepfold import people, relink

    if plan is not None:
        for path, kind in found.items():
            if kind == "person":  # its voice samples and drafts: not named one by one
                scrub._would(plan, "voice samples and drafts", None)
            scrub._would(plan, "page", path, 1)
        return {"page": len(found)}
    removed: dict = {}
    for path, kind in found.items():
        if kind == "person":
            for k, n in people.drop_voice(vault, people.PREFIX + notes[path].id).items():
                removed[k] = removed.get(k, 0) + n
    with vault.lock():  # the files go together: one lock, not one each
        removed["page"] = sum(int(vault.remove(p)) for p in found)
    if "person" in found.values():
        relink.apply(vault, relink.people_fixes(vault))  # drop them from the hub
    return removed


def _pages(vault: Vault, ids: list[str], also: tuple[str, ...], plan: list | None = None) -> dict:
    """The forget of `ids`; with `plan` (a list) the dry run of it: the same walk, every write
    recorded in `plan` and none made (see `dry_run`)."""
    seams.check(vault.root, "write")
    found: dict[Path, str] = {}  # two ids of one page are one page
    for id in ids:
        kind, path = scope._page(vault, id)
        found[path] = kind
    notes = {p: _read(vault, p, kind) for p, kind in found.items()}
    known = matching._known(vault)  # before the pages go: their own aliases count
    target = _gather(vault, found, notes, known, also)
    target.extra += _link_notes(vault, found)
    # write-ahead, before anything is removed. The flags come first: the ledger redacts the
    # forgotten ids in the links on read. Then the phrases, then the pages' entries (what lets
    # the periodic pass delete them): a forget that stops after the entries is finished by
    # `resweep.reapply_due`; one that stops before them has removed nothing
    target.flagged = _flag_derived(vault, {n.id for n in notes.values()}, plan)
    if plan is None:
        sweep._phrases_first(vault, target.texts, names=target.names, more=target.more, known=known)
        held = tombstone.add(vault, target.hashes, "page")
    removed = _remove_pages(vault, found, notes, plan)
    if target.chats:
        removed["chats"] = chat_stores._drop_chats(vault, list(target.chats.values()), plan)
    chat_stores._drop_night(
        vault,
        [
            *(n.id for n in notes.values()),
            *(f"{c.get('source')}:{c.get('chat_id')}" for c in target.chats.values()),
        ],
        plan,
    )
    removed.update(
        sweep._sweep(
            vault,
            target.texts,
            refs=target.refs,
            names=target.names,
            more=target.more,
            known=known,
            plan=plan,
        )
    )
    n = len(target.paths)
    target.what = f"{next(iter(found.values()))} page {target.paths[0]}" if n == 1 else f"{n} pages"
    if plan is not None:
        return _dry_finish(vault, plan, found, target, removed)
    removed["tombstone"] = removed.get("tombstone", 0) + held
    removed["flagged"] = len(target.flagged)
    removed.update(stores._finish(vault))
    return receipt._receipt(removed, vault, target, rules=receipt._refresh_rules(vault))


def _dry_finish(vault: Vault, plan: list, found: dict, target, removed: dict) -> dict:
    """A dry run's end: the removed pages are not swept as pages (the forget takes them whole),
    the index and vector stores are listed as may change (their rows are counted only by a
    forget), and the backups that keep a copy are named as the receipt names them."""
    unread = removed.pop("unread", 0)
    gone = {str(p) for p in found}
    plan[:] = [r for r in plan if not (r["store"] == "pages" and str(r["path"]) in gone)]
    for store, rel in (("index", ".keepfold/index.db"), ("vectors", ".keepfold/vectors.db")):
        if (p := cachedir.at(vault.root, rel)).exists():
            scrub._would(plan, store, p)  # may change: not counted
    return {
        "what": target.what,
        "rows": plan,
        "removed": removed,
        "left": [*receipt._backup_left(vault.root), *receipt._unread_left(unread)],
    }


def dry_run(vault: Vault, id: str) -> dict:
    """`forget --dry-run` for a page: what `forget(vault, id)` would remove and change, written
    nowhere. The same walk as the forget (`_pages` with a plan), so the places it lists are the
    places the forget touches. A claim line is not covered (its forget writes first)."""
    if scope.CLAIM_RE.match(id.strip()):
        raise invalid(
            "The dry run covers pages; a claim line is forgotten with forget, not listed."
        )
    out = _pages(vault, [id], (), plan=[])
    rows = [
        {"store": r["store"], "where": _rel(vault.root, r["path"]), "n": r["n"]}
        for r in out.pop("rows")
    ]
    return {**out, "rows": rows}


def _rel(root: Path, p: Path | None) -> str:
    """A dry run's place as the vault names it; a file outside the vault by its name only."""
    if p is None:
        return ""
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return p.name


@_flow
def claim(vault: Vault, page_: str | None, cid: str, also: tuple[str, ...] = ()) -> dict:
    """Forget one claim line and the `## Past` lines that led to it, from every store."""
    from keepfold import claims, review

    seams.check(vault.root, "write")
    rows = scope._claim_rows(vault, page_, cid)
    pg = rows[0]["page"]
    path = vault.path_for("me", pg)
    gone: list[dict] = []
    texts = {
        claims._MARK.sub("", r["text"]).strip()
        for r in claims.drop(path.read_text(encoding="utf-8"), pg, cid)[1]
    } | set(also)
    known = matching._known(vault)
    # write-ahead, as `_pages`: the flags, the words of the line and its `## Past` lines, then
    # the entry that lets a restore or the periodic pass drop the line
    flagged = _flag_derived(vault, {f"me/{pg}^{cid}"})
    sweep._phrases_first(vault, texts, known=known)
    tombstone.add(vault, [tombstone.claim_entry(pg, cid)], "line")

    def change(text: str) -> str:
        new, got = claims.drop(text, pg, cid)
        gone[:] = got
        return new

    vault.update_text(path, change, scan=False)  # it only removes a line
    hashes = {review.text_hash(r["text"]) for r in gone} | {
        review.line_hash(r["line"]) for r in gone
    }
    removed = {
        "lines": len(gone),
        "flagged": len(flagged),
        **sweep._sweep(vault, texts, hashes, known=known),
    }
    removed.update(stores._finish(vault))
    target = scope.Forgotten(
        what=f"a line on me/{pg}",
        paths=[f"me/{pg}.md"],
        texts=texts,
        known=known,
        flagged=flagged,
    )
    return receipt._receipt(removed, vault, target, rules=receipt._refresh_rules(vault))


GRACE_H = 24  # a //forget's sweep waits this long (Undo in Needs you); its retire is at once


def _hours_old(e: dict, now: datetime) -> float:
    """Hours since event `e` was stamped (a stamp that does not parse counts as old)."""
    try:
        then = datetime.strptime(str(e.get("ts")), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return float("inf")
    return (now - then).total_seconds() / 3600


def _open_due(events) -> list[dict]:
    """The //forget lines tags retired and queued (`forget_due` log events), oldest first, but
    those a `forget_done` names (its `ref`) or a void voided."""
    events = list(events)

    def kind(e):
        return e.get("kind") == "log" and isinstance(p := e.get("payload"), dict) and p.get("kind")

    closed = {e["payload"].get("ref") for e in events if kind(e) == "forget_done"} | {
        e.get("ref") for e in events if e.get("kind") == "void"
    }
    return [e for e in events if kind(e) == "forget_due" and e["id"] not in closed]


def due(events, now: datetime | None = None) -> list[dict]:
    """The open //forget sweeps whose GRACE_H hours have passed by `now` (UTC; now: this moment)."""
    now = now or datetime.now(UTC)
    return [e for e in _open_due(events) if _hours_old(e, now) >= GRACE_H]


def waiting(events, now: datetime | None = None) -> list[dict]:
    """The open //forget sweeps still inside their grace: {key (the event's id), page, claim,
    text, hours (whole hours left, at least 1)}. A void of the event (Undo) cancels the sweep."""
    now = now or datetime.now(UTC)
    return [
        {
            "key": e["id"],
            "page": e["payload"].get("page"),
            "claim": e["payload"].get("claim"),
            "text": str(e["payload"].get("text") or ""),
            "hours": max(1, math.ceil(GRACE_H - _hours_old(e, now))),
        }
        for e in _open_due(events)
        if _hours_old(e, now) < GRACE_H
    ]


def retire_of(events, key: str) -> dict | None:
    """The `change` event that retired the line of the open //forget sweep `key` (a
    `forget_due` event's id): the same session, a retire of that page's line. Undo in Needs you
    restores the line through it (`undo.undo_event`). None when the sweep is not open or no
    such event is in the log (a line retired by hand earlier, or already restored)."""
    events = list(events)
    due = next((e for e in _open_due(events) if e["id"] == key), None)
    if due is None:
        return None
    p, voided = due["payload"], {e.get("ref") for e in events if e.get("kind") == "void"}
    for e in reversed(events):
        c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and e.get("session") == due.get("session")
            and e["id"] not in voided
            and (c.get("kind"), c.get("op"), c.get("id")) == ("me", "retire", p.get("page"))
            and p.get("claim")
            in (c["claim"] if isinstance(c.get("claim"), list) else [c.get("claim")])
        ):
            return e
    return None


def run_due(vault: Vault) -> list[dict]:
    """Each `due` //forget swept from every store (`claim`; the line is in `## Past` by now),
    then a `forget_done` log event with the receipt's counts only (its `left` quotes the
    text). A line gone meanwhile (a CLI forget) has only the //forget's words swept. Only the
    Keepfold app's periodic pass runs this, GRACE_H hours after the //forget (`due`). The
    receipts."""
    from keepfold.events import EventLog

    resweep.reapply_due(vault)  # another device's forgets, synced in, first
    evlog, out = EventLog(vault), []
    for e in due(evlog.iter_events()):
        p = e["payload"]
        text = str(p.get("text") or "")
        try:
            out.append(claim(vault, p.get("page"), str(p.get("claim")), also=(text,)))
            removed = out[-1]["removed"]
        except VaultError as err:
            if err.code != "unknown_id":
                raise
            removed = sweep._sweep(vault, {text})
        evlog.append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "forget_done", "ref": e["id"], "removed": removed}},
        )
    return out


@_flow
def browse(vault: Vault, rule, what: str) -> dict:
    """`keepfold browse forget`: `purge` (every browse store), then the shared finish and the
    browse stores compacted. The receipt; `removed` holds purge's counts too."""
    from keepfold.browse import forget as bf
    from keepfold.browse import sites

    seams.check(vault.root, "write")
    held = tombstone.add(vault, tombstone.host_entries(rule.hosts), "browse")  # before an import
    dropped: set[str] = set()  # a category's sites: their hosts join the tombstone
    removed = Counter(bf.purge(vault, rule, hosts=dropped))
    held += tombstone.add(vault, tombstone.host_entries(dropped), "browse")
    fin = stores._finish(vault, build=False)
    fin.pop("index").release()  # no page's text is named in this receipt: the file closes now
    removed.update(fin)  # adds
    with sites.busy(vault, bf.FORGET_WAIT_S):
        removed["compacted"] += sum(
            stores._compact(p) for p in stores._stores(vault.root, stores.BROWSE_DBS)
        )
    removed["tombstone"] = held
    left = [
        "Your browsers still hold their recent history: "
        + (
            "Keepfold leaves these sites out of every import from now on."
            if held
            else "add it to browse.deny_domains (or set the category to skip) so the next "
            "import leaves it out."
        )
    ]
    return receipt._receipt(
        removed, vault, scope.Forgotten(what=what, paths=["browse"], extra=left)
    )
