"""Writing one chat's page: the ledger, tombstone, category and edit rules.

`one` handles a transcript and `one_chat` a session that is not a transcript file (`keepfold
import hermes`); both end in `_land`, which writes, updates or leaves alone the page `build`
made. A page is rewritten only while its body (less a `Topics:` line) is still what was written:
an owner's edit or deletion and a chat saved by hand are left alone. A chat in a category the
owner set to skip is never written; a local-only one is written private. Every write goes
through `keepfold.vault`.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from keepfold import chats, render, tags, tombstone, topics
from keepfold.browse import privacy
from keepfold.chat_import.context import EXPORT, Ctx, _merged
from keepfold.chat_import.ledger import UNDONE, _event, _ledger, _pid
from keepfold.chat_import.page import AGENTS, LABELS, Page, _hash, build, page_id
from keepfold.chat_import.readers import read
from keepfold.chat_import.summary import _GONE, Chat, _when
from keepfold.chat_import.transcripts import EXPORTED
from keepfold.events import EventLog
from keepfold.skill_use import skill_use_payload
from keepfold.vault import Vault, VaultError, _dump_fm, _load_fm, _newline, _split, truthy

log = logging.getLogger("keepfold.chat_import")


@dataclass
class Writer:
    """What a pass writes with: the vault, its event log, the pass's `Ctx` and the ledger
    (kept current as chats are written). `dry_run` writes nothing and says what would happen."""

    vault: Vault
    evlog: EventLog
    ctx: Ctx
    ledger: dict
    dry_run: bool = False
    everything: bool = True  # False: the exported one-turn chats are left out (a CLI import)


@dataclass
class _Job:
    """One chat on its way to a page: where it came from, what was read of it (`chat`, and
    `rec`, the STATE record to keep), the ledger keys the page is written for and what the
    ledger already held (`had`)."""

    source: str
    path: Path
    chat: Chat
    rec: dict
    keys: list
    had: dict | None


@dataclass
class _Plan:
    """What `_land` decided for a job's page: its id and file, the hash of the body to write,
    the audience of its category and, for a local-only one, that category."""

    page: Page
    pid: str
    h: str
    md: Path
    audience: str
    category: str | None


class _Edited(Exception):
    """The page's body is no longer the one that was written: the owner edited it."""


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
        if row := _private_row(vault, ctx, p, pid):
            out[pid] = row
    return sorted(out.values(), key=lambda r: (r["date"], r["id"]), reverse=True)


def _private_row(vault: Vault, ctx: Ctx, entry: dict, pid: str) -> dict | None:
    """`made_private`'s row for one ledger entry; None when its page is gone or not private."""
    try:
        n = vault.read("resource", pid)
    except VaultError:
        return None
    if n.fields.get("private") is not True:
        return None
    cat = entry.get("category")
    if not isinstance(cat, str):
        cat, audience = ctx.judge(n.body)
        if audience != "local" or cat is None:
            return None
    return {
        "id": pid,
        "title": render.plain(str(n.fields.get("title") or pid)),
        "app": LABELS.get(entry.get("source"), str(entry.get("source") or "")),
        "date": str(n.fields.get("date") or ""),
        "category": cat,
    }


def _updated_frontmatter(fm: str, nl: str, h1: str, page: Page, private: bool) -> str:
    """The page's frontmatter: its title follows the heading `page` brings unless the owner
    renamed it, and `private` sets `private: true` (never unset)."""
    data = _load_fm(fm)
    retitle = data.get("title") == h1 != page.title
    if not (retitle or (private and not truthy(data.get("private")))):
        return fm
    if retitle:
        data["title"] = page.title
    if private:
        data["private"] = True
    return _dump_fm(data, nl)


def _changed(text: str, page: Page, was: str, private: bool) -> str:
    """A page file's text with its body replaced by `page`'s, keeping its `Topics:` line and
    line ends. _Edited when the body is no longer the one hashed `was`."""
    parts = _split(text)
    if parts is None:
        raise _Edited
    head, fm, close, body = parts
    if _hash(body) != was:
        raise _Edited
    nl = _newline(text)
    m = topics.TOP_RE.search(body)
    h1 = body.lstrip().split("\n", 1)[0].removeprefix("# ").strip()
    fm = _updated_frontmatter(fm, nl, h1, page, private)
    new = topics._topics_line(page.body, m[0] if m else None, "\n")
    return head + fm + close + new.replace("\n", nl)


def _rewrite(vault: Vault, path: Path, page: Page, was: str, private: bool) -> None:
    """Replace the page body, keeping its `Topics:` line and frontmatter (the title follows the
    heading unless the owner renamed it); `private` sets `private: true` (never unset).
    _Edited when the body is no longer the one hashed `was`."""
    vault.update_text(path, lambda text: _changed(text, page, was, private), cap=False)


def _closed_to_import(had: dict | None) -> str | None:
    """The count's name when the ledger says this chat is never imported: the owner undid its
    import ("undone") or saved it by hand ("saved_by_hand")."""
    if had is UNDONE:
        return "undone"
    if had is not None and not had.get("auto"):
        return "saved_by_hand"
    return None


def one(
    writer: Writer,
    source: str,
    path: Path,
    prev: dict | None = None,
    pace: Callable[[], None] = lambda: None,
) -> tuple[str, dict]:
    """Write or update one transcript's page from its STATE record `prev`; returns what
    happened (a count's name) and the new record. A chat the owner forgot is skipped, first
    of all, and its turns lose each forgotten phrase (`_GONE`)."""
    tomb = tombstone.load(writer.vault)
    if tomb.chat(source, chats._cid(path)):
        return "forgotten", {"adopted": "forgotten"}
    token = _GONE.set(tomb or None)
    try:
        return _one(writer, source, path, prev, pace)
    finally:
        _GONE.reset(token)


def _with_partner(
    writer: Writer, source: str, path: Path, c: Chat, had: dict | None, *, pace: Callable[[], None]
) -> tuple[Chat, list, dict | None]:
    """A claude.ai export and its live Chat-tab log are one chat: the merged chat, the ledger
    keys of both (the page is written for each) and the ledger entry that holds the page. Any
    other chat comes back as it is, with its own key."""
    keys = [(source, chats._cid(path))]
    if source not in (EXPORT[1], chats.LIVE) or (other := writer.ctx.partner(path)) is None:
        return c, keys, had
    other_key = (EXPORT[1] if source == chats.LIVE else chats.LIVE, chats._cid(other))
    theirs_entry = writer.ledger.get(other_key)
    mine, theirs = _pid(had), _pid(theirs_entry)
    # a hand-saved partner, or two pages already (written before this rule), stay apart
    if (theirs_entry is None or theirs_entry.get("auto")) and not (
        mine and theirs and mine != theirs
    ):
        export, live = (path, other) if source == EXPORT[1] else (other, path)
        keys.append(other_key)
        return _merged(export, live, pace), keys, had if mine else theirs_entry
    return c, keys, had


def _too_small(c: Chat, source: str, writer: Writer, had: dict | None) -> str | None:
    """The count's name for a chat with nothing of the user's ("empty"), or an exported one with
    a single question ("one_turn": not worth a page in a bulk import unless `everything`)."""
    if not c.n:
        return "empty"
    if c.n < 2 and source in EXPORTED and not writer.everything and had is None:
        return "one_turn"
    return None


def _one(
    writer: Writer, source: str, path: Path, prev: dict | None, pace: Callable[[], None]
) -> tuple[str, dict]:
    """`one` with the tombstone in force: the chat read, paired and landed."""
    had = writer.ledger.get((source, chats._cid(path)))
    if why := _closed_to_import(had):
        return why, {}
    if prev and isinstance(prev.get("adopted"), str):
        return "earlier_import", prev
    c, rec = read(path, prev, pace, source)
    if why := _too_small(c, source, writer, had):
        return why, rec
    if writer.ctx.excluded(c.cwd):
        return "excluded_folder", rec
    c, keys, had = _with_partner(writer, source, path, c, had, pace=pace)
    if c.off or writer.ctx.marked_off(path.stem):  # STATE keeps no text of it either
        return "off_chat", {**rec, "chat": Chat(n=c.n, off=True).dump()} if rec else rec
    return _land(writer, _Job(source, path, c, rec, keys, had))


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
    cid = chats._cid(path)
    if tomb.chat(source, cid):
        return "forgotten"
    had = ledger.get((source, cid))
    if why := _closed_to_import(had):
        return why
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
        job = _Job(source, path, c, {}, [(source, cid)], had)
        return _land(Writer(vault, evlog, ctx, ledger, dry_run), job)[0]
    finally:
        _GONE.reset(token)


def _save_tags(writer: Writer, c: Chat, cid: str) -> None:
    """Propose the chat's //tags. An import is no proof the owner typed them (tags.SAID), so
    they only propose; a failure is logged, and the page is still written."""
    try:
        tags.apply_in(
            writer.vault,
            [tuple(t) for t in c.tags],
            writer.evlog,
            forget_said=False,
            said=tags.SAID["import"],
        )
    except (OSError, ValueError, VaultError) as e:
        log.warning(
            "chat import: the //tags of %s not saved (%s)",
            cid,
            getattr(e, "code", type(e).__name__),
        )


def _save_skill_use(writer: Writer, c: Chat, cid: str, source: str, title: str) -> None:
    """One `skill_use` event for the chat: names only, source `imported`, dated the chat's last
    day. The key holds the chat, so a re-import adds nothing (a chat that later used more names
    keeps its first set: one event per chat). `title` is the page's own, so no new text is
    stored; "" for a private chat. A failure is logged, and the page is still written."""
    key = "skill-use:" + hashlib.sha1(f"{source}:{cid}".encode()).hexdigest()[:16]
    try:
        payload = skill_use_payload(
            writer.vault, {"used": c.used, **({"task": title} if title else {})}
        )
        writer.evlog.append(
            session="import",
            kind="log",
            source="imported",
            key=key,
            fields={"payload": payload},
            now=_when(c.last),
        )
    except (OSError, ValueError, VaultError) as e:
        # debug: a resumed chat's changed names hit the key rule on every pass
        log.debug("chat import: skill use of %s not saved (%s)", cid, getattr(e, "code", "x"))


def _mark(writer: Writer, job: _Job, plan: _Plan) -> None:
    """The chat_saved ledger line for each key whose entry is missing or out of date."""
    if writer.dry_run:
        return
    for key in job.keys:
        entry = writer.ledger.get(key)
        if entry is None or entry.get("hash") != plan.h or _pid(entry) != plan.pid:
            _event(
                writer.evlog,
                writer.ledger,
                key,
                title=plan.page.title,
                pid=plan.pid,
                h=plan.h,
                category=plan.category,
            )


def _create(writer: Writer, job: _Job, plan: _Plan) -> str:
    """The page file is missing: a first import writes it; one the owner deleted stays gone."""
    if job.had is not None:
        return "deleted_by_you"  # never brought back
    fields = {
        "title": plan.page.title,
        "kind": "resource",
        "resource_type": "other",
        "status": "reference",
        "covers": [],
        "related": plan.page.related,
        "date": plan.page.day,
        **({"private": True} if plan.audience == "local" else {}),
    }
    if not writer.dry_run:
        writer.vault.create_note(
            "resource", plan.pid, fields, plan.page.body, folder=writer.ctx.folder, cap=False
        )
    _mark(writer, job, plan)
    return "saved"


def _update(writer: Writer, job: _Job, plan: _Plan) -> str:
    """The page file exists: rewrite it while it is still what was written, else leave it."""
    now = _hash(writer.vault.read("resource", plan.pid).body)
    if now == plan.h:
        _mark(writer, job, plan)
        return "unchanged"
    if job.had is None or job.had.get("hash") != now:
        return "edited_by_you"
    try:
        if not writer.dry_run:
            _rewrite(writer.vault, plan.md, plan.page, now, plan.audience == "local")
    except _Edited:
        return "edited_by_you"
    _mark(writer, job, plan)
    return "updated"


def _land(writer: Writer, job: _Job) -> tuple[str, dict]:
    """`_one`'s second half: the built page written, updated or left as it is."""
    c, ctx = job.chat, writer.ctx
    page = build(job.source, job.path, c, ctx)
    cat, audience = ctx.judge(page.text)
    if audience == "skip":
        return "skipped_category", job.rec
    # a private (local-only) chat's tags stay in its private page, off the shared me/* pages
    if c.tags and audience != "local" and not writer.dry_run:
        _save_tags(writer, c, chats._cid(job.path))
    if c.used and not writer.dry_run:
        task = "" if audience == "local" else " ".join(page.title.split())[:100]
        _save_skill_use(writer, c, chats._cid(job.path), job.source, task)
    pid = _pid(job.had)
    if pid is None and job.source not in AGENTS and (old := ctx.duplicate(job.source, c, page.day)):
        # kept in STATE only, not the event log: thousands of these would each cost an append
        return "earlier_import", {"adopted": old}
    pid = pid or page_id(job.source, job.path, page)
    plan = _Plan(
        page,
        pid,
        _hash(page.body),
        writer.vault.path_for("resource", pid),
        audience,
        cat if audience == "local" else None,
    )
    land = _create if not plan.md.is_file() else _update
    return land(writer, job, plan), job.rec
