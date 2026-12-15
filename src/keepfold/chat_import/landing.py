"""Writing one chat's page: the ledger, tombstone, category and edit rules."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from keepfold import (
    chats,
    render,
    tags,
    tombstone,
    topics,
)
from keepfold.browse import privacy
from keepfold.chat_import.context import EXPORT, Ctx, _merged
from keepfold.chat_import.ledger import UNDONE, _event, _ledger, _pid
from keepfold.chat_import.page import AGENTS, LABELS, Page, _hash, build, page_id
from keepfold.chat_import.readers import read
from keepfold.chat_import.summary import _GONE, Chat
from keepfold.events import EventLog
from keepfold.vault import (
    Vault,
    VaultError,
    _dump_fm,
    _load_fm,
    _newline,
    _split,
    truthy,
)

log = logging.getLogger("keepfold.chat_import")


class _Edited(Exception):
    pass


def _rewrite(vault: Vault, path: Path, page: Page, was: str, private: bool) -> None:
    """Replace the page body, keeping its `Topics:` line and frontmatter (the title follows the
    heading unless the owner renamed it); `private` sets `private: true` (never unset).
    _Edited when the body is no longer the one hashed `was`."""

    def change(text: str) -> str:
        parts = _split(text)
        if parts is None:
            raise _Edited
        head, fm, close, body = parts
        if _hash(body) != was:
            raise _Edited
        nl = _newline(text)
        m = topics.TOP_RE.search(body)
        data = _load_fm(fm)
        h1 = body.lstrip().split("\n", 1)[0].removeprefix("# ").strip()
        retitle = data.get("title") == h1 != page.title
        if retitle or (private and not truthy(data.get("private"))):
            if retitle:
                data["title"] = page.title
            if private:
                data["private"] = True
            fm = _dump_fm(data, nl)
        new = topics._topics_line(page.body, m[0] if m else None, "\n")
        return head + fm + close + new.replace("\n", nl)

    vault.update_text(path, change, cap=False)


def one(
    vault: Vault,
    evlog: EventLog,
    ctx: Ctx,
    ledger: dict,
    source: str,
    path: Path,
    prev: dict | None = None,
    pace: Callable[[], None] = lambda: None,
) -> tuple[str, dict]:
    """Write or update one transcript's page from its STATE record `prev`; returns what
    happened (a count's name) and the new record. R17: a chat the owner forgot is skipped, first
    of all, and its turns lose each forgotten phrase (`_GONE`)."""
    tomb = tombstone.load(vault)
    if tomb.chat(source, chats._cid(path)):
        return "forgotten", {"adopted": "forgotten"}
    token = _GONE.set(tomb or None)
    try:
        return _one(vault, evlog, ctx, ledger, source, path, prev, pace)
    finally:
        _GONE.reset(token)


def _one(
    vault: Vault,
    evlog: EventLog,
    ctx: Ctx,
    ledger: dict,
    source: str,
    path: Path,
    prev: dict | None,
    pace: Callable[[], None],
) -> tuple[str, dict]:
    cid = chats._cid(path)
    had = ledger.get((source, cid))
    if had is UNDONE:  # the owner undid its import: never brought back
        return "undone", {}
    if had is not None and not had.get("auto"):
        return "saved_by_hand", {}
    if prev and isinstance(prev.get("adopted"), str):
        return "earlier_import", prev
    c, rec = read(path, prev, pace, source)
    if not c.n:
        return "empty", rec
    if ctx.excluded(c.cwd):
        return "excluded_folder", rec
    keys = [(source, cid)]  # the ledger keys this page is written for
    if source in (EXPORT[1], chats.LIVE) and (other := ctx.partner(path)) is not None:
        okey = (EXPORT[1] if source == chats.LIVE else chats.LIVE, chats._cid(other))
        o = ledger.get(okey)
        mine, theirs = _pid(had), _pid(o)
        # a hand-saved partner, or two pages already (written before this rule), stay apart
        if (o is None or o.get("auto")) and not (mine and theirs and mine != theirs):
            c = _merged(*((path, other) if source == EXPORT[1] else (other, path)), pace)
            keys.append(okey)
            had = had if mine else o
    if c.off or ctx.marked_off(path.stem):  # A24: STATE keeps no text of it either
        return "off_chat", {**rec, "chat": Chat(n=c.n, off=True).dump()} if rec else rec
    return _land(vault, evlog, ctx, ledger, source, path, c, rec, keys, had)


def one_chat(
    vault: Vault,
    evlog: EventLog,
    ctx: Ctx,
    ledger: dict,
    source: str,
    path: Path,
    turns: list[tuple[str, str]],
    dry_run: bool = False,
) -> str:
    """The chat page for a session that is not a transcript file (`keepfold import hermes`):
    `turns` are the owner's (ISO timestamp, text) in order, `path` a stand-in whose parent name
    and stem make the chat id. The same ledger, tombstone, category and edit rules as `one`;
    returns the count's name. `dry_run` writes nothing (and says what would happen)."""
    tomb = tombstone.load(vault)
    if tomb.chat(source, chats._cid(path)):
        return "forgotten"
    had = ledger.get((source, chats._cid(path)))
    if had is UNDONE:
        return "undone"
    if had is not None and not had.get("auto"):
        return "saved_by_hand"
    token = _GONE.set(tomb or None)
    try:
        c = Chat()
        for ts, text in turns:
            c.turn(ts, text)
            c.last = ts
        if not c.n:
            return "empty"
        if c.off or ctx.marked_off(path.stem):
            return "off_chat"
        return _land(
            vault,
            evlog,
            ctx,
            ledger,
            source,
            path,
            c,
            {},
            [(source, chats._cid(path))],
            had,
            dry_run,
        )[0]
    finally:
        _GONE.reset(token)


def _land(
    vault: Vault,
    evlog: EventLog,
    ctx: Ctx,
    ledger: dict,
    source: str,
    path: Path,
    c: Chat,
    rec: dict,
    keys: list,
    had: dict | None,
    dry_run: bool = False,
) -> tuple[str, dict]:
    """`_one`'s second half: the built page written, updated or left as it is."""
    cid = chats._cid(path)
    page = build(source, path, c, ctx)
    cat, audience = ctx.judge(page.text)
    if audience == "skip":
        return "skipped_category", rec
    # D-15: an import is no proof the owner typed a //tag (tags.SAID), so its tags only
    # propose; a private (local-only) chat's stay in its private page, off the shared me/* pages
    if c.tags and audience != "local" and not dry_run:
        try:
            tags.apply_in(
                vault,
                [tuple(t) for t in c.tags],
                evlog,
                forget_said=False,
                said=tags.SAID["import"],
            )
        except (OSError, ValueError, VaultError) as e:  # the page is still written
            log.warning(
                "chat import: the //tags of %s not saved (%s)",
                cid,
                getattr(e, "code", type(e).__name__),
            )
    pid = _pid(had)
    if pid is None and source not in AGENTS and (old := ctx.duplicate(source, c, page.day)):
        # kept in STATE only, not the event log: thousands of these would each cost an append
        return "earlier_import", {"adopted": old}
    pid = pid or page_id(source, path, page)
    h, md = _hash(page.body), vault.path_for("resource", pid)

    def mark() -> None:
        for s, i in keys if not dry_run else ():
            e = ledger.get((s, i))
            if e is None or e.get("hash") != h or _pid(e) != pid:
                _event(
                    evlog, ledger, s, i, page.title, pid, h, cat if audience == "local" else None
                )

    if not md.is_file():
        if had is not None:
            return "deleted_by_you", rec  # never brought back
        fields = {
            "title": page.title,
            "kind": "resource",
            "resource_type": "other",
            "status": "reference",
            "covers": [],
            "related": page.related,
            "date": page.day,
            **({"private": True} if audience == "local" else {}),
        }
        if not dry_run:
            vault.create_note("resource", pid, fields, page.body, folder=ctx.folder, cap=False)
        mark()
        return "saved", rec
    now = _hash(vault.read("resource", pid).body)
    if now == h:
        mark()
        return "unchanged", rec
    if had is None or had.get("hash") != now:
        return "edited_by_you", rec
    try:
        if not dry_run:
            _rewrite(vault, md, page, now, audience == "local")
    except _Edited:
        return "edited_by_you", rec
    mark()
    return "updated", rec


def made_private(vault: Vault, events, settings: privacy.Settings | None = None) -> list[dict]:
    """The imported chats this module wrote private for a sensitive category and that are still
    private, newest first: [{id, title, app, date, category}]; titles plain (`render.plain`),
    never chat text. The category is the one recorded when the page was written; a page
    written before it was recorded is judged again from its body under the settings of now
    (listed only when that category is local-only)."""
    ctx = Ctx(vault, settings)
    out: dict[str, dict] = {}
    for p in _ledger(events).values():
        pid = _pid(p)
        if not p.get("auto") or pid is None or pid in out:
            continue
        try:
            n = vault.read("resource", pid)
        except VaultError:
            continue
        if n.fields.get("private") is not True:
            continue
        cat = p.get("category")
        if not isinstance(cat, str):
            cat, aud = ctx.judge(n.body)
            if aud != "local" or cat is None:
                continue
        out[pid] = {
            "id": pid,
            "title": render.plain(str(n.fields.get("title") or pid)),
            "app": LABELS.get(p.get("source"), str(p.get("source") or "")),
            "date": str(n.fields.get("date") or ""),
            "category": cat,
        }
    return sorted(out.values(), key=lambda r: (r["date"], r["id"]), reverse=True)
