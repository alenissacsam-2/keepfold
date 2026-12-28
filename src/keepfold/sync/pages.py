"""Pages in a sync: which ones changed here, and what happens to one that arrives.

A page is known by `<kind>:<id>`, not by its path, so two devices with different folder layouts
still agree on it; every path comes from the vault (`path_for`, `note_entries`). Browse day pages
and roll-ups are left out: each device makes its own. A page's hash leaves out the derived
`keepfold_status` and `keepfold_next` lines (events decide them, and each device restamps them).

`scan` keeps the state's record of the files (mtime and size, so an unchanged page is not read
again) and `pending` lists the pages whose hash is not the one last agreed with the relay.
`apply` writes one that arrived, by one rule: over a missing page, or over a page that is the very
text sent, or over a page that still has the sender's `base` hash; anything else is a conflict, and
the incoming text becomes a copy beside the page that `sync_copies` and `sync_resolve` know, so
neither side's text is lost and no note ever holds conflict markers. Text that was forgotten
(`sync_resolve.forgotten`) is refused. Every write goes through `keepfold.vault`.

A page deleted here travels as `{kind, id, rel, deleted: True, base}` (`base`: the text's hash the
relay last agreed). The receiver deletes its copy only when it still has that hash, so an edit
made there is kept (and goes back as the page), and what it deletes is in its git history (the
round commits it). A forgotten page is never sent as a deletion: the forget has its own, stronger
path (`forget.sweep_synced`).

Shortcut: a page rewritten with the same size inside one mtime tick is not seen until it changes
again (the vault's own parse cache has the same limit).
"""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from keepfold import sync_copies, sync_resolve, tombstone
from keepfold.vault import ID_RE, Vault, VaultError

SKIP_KINDS = ("browse", "rollup")
_HASH = re.compile(r"[0-9a-f]{64}")
COPY_TRIES = 120  # seconds tried for a free conflict-copy name


def is_page_id(page_id: str) -> bool:
    """A page's id, not a conflict copy's file stem: a copy whose signer tag is all digits
    (`zebra.sync-conflict-20261228-180405-6176483`) fits ID_RE too, and would travel as a page."""
    return bool(ID_RE.fullmatch(page_id)) and sync_copies.original(page_id + ".md") is None


def digest(text: str) -> str:
    return hashlib.sha256(sync_resolve.strip_props(text).encode()).hexdigest()


def page_key(kind: str, page_id: str) -> str:
    return f"{kind}:{page_id}"


def _read(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8")
    except OSError, UnicodeDecodeError:
        return None


def _record(entry: os.DirEntry, was: dict | None) -> dict | None:
    """The state's record of the page file `entry`: `was` when its mtime and size still match,
    else the file read and hashed; None when it cannot be read."""
    try:
        st = entry.stat()
    except OSError:
        return None
    if was and (was["m"], was["s"]) == (st.st_mtime_ns, st.st_size):
        return was
    if (text := _read(Path(entry.path))) is None:
        return None
    return {"m": st.st_mtime_ns, "s": st.st_size, "h": digest(text), "k": was["k"] if was else None}


def scan(vault: Vault, state: dict) -> None:
    """Bring the state's record of the vault's pages up to date: pages that changed are read and
    hashed, pages that went are dropped (one that had an agreed hash is a deletion to send,
    `state["deleted"]`, until it is sent or the page is back). Each page keeps its agreed hash."""
    old, seen = state["pages"], {}
    for kind in (k for k in Vault.KIND_DIRS if k not in SKIP_KINDS):
        for entry in vault.note_entries(kind):
            page_id = entry.name.rsplit(".", 1)[0]
            if not is_page_id(page_id):  # a conflict copy, or a file that is no page
                continue
            key = page_key(kind, page_id)
            if record := _record(entry, old.get(key)):
                seen[key] = record
    deleted = state["deleted"]
    for key in seen:
        deleted.pop(key, None)  # the page is back
    for key, entry in old.items():
        if key not in seen and entry["k"]:
            deleted[key] = entry["k"]
    state["pages"] = seen


def settle_all(state: dict) -> None:
    """Take every page as agreed (a device with nobody to send to: what it has now is the start)."""
    for entry in state["pages"].values():
        entry["k"] = entry["h"]
    state["deleted"].clear()


def pending(
    vault: Vault, state: dict, tomb: tombstone.Tombstone, *, everything: bool = False
) -> list[dict]:
    """Each page that changed since it was last agreed, as it goes in a bundle: `{kind, id, rel,
    text, base}`, then each deletion `{kind, id, rel, deleted, base}`. A page holding forgotten text
    is left out, and a forgotten page's deletion. `everything`: every page, no deletions (a
    catch-up for a device that has none of the earlier bundles)."""
    out = []
    for key, entry in sorted(state["pages"].items()):
        if entry["h"] == entry["k"] and not everything:
            continue
        kind, page_id = key.split(":", 1)
        path = vault.path_for(kind, page_id)
        text = _read(path)
        rel = path.relative_to(vault.root).as_posix()
        if text is None or sync_resolve.forgotten(tomb, rel, text):
            continue
        page = {"kind": kind, "id": page_id, "rel": rel, "text": text, "base": entry["k"]}
        out.append(page)
    for key, base in sorted({} if everything else state["deleted"].items()):
        kind, page_id = key.split(":", 1)
        rel = vault.path_for(kind, page_id).relative_to(vault.root).as_posix()
        if tomb.page(rel):
            state["deleted"].pop(key)  # a forget's own path deletes it on the others
        else:
            out.append({"kind": kind, "id": page_id, "rel": rel, "deleted": True, "base": base})
    return out


def mark_sent(state: dict, sent: list[dict]) -> None:
    """The pages in a written bundle are agreed at the hash of the text they were sent with; one
    edited since still differs and goes again. A deletion in it is sent."""
    for page in sent:
        key = page_key(page["kind"], page["id"])
        if page.get("deleted"):
            state["deleted"].pop(key, None)
        elif entry := state["pages"].get(key):
            entry["k"] = digest(page["text"])


def _settle(state: dict, key: str, path: Path, h: str) -> None:
    st = path.stat()
    state["pages"][key] = {"m": st.st_mtime_ns, "s": st.st_size, "h": h, "k": h}


def _valid(page: object) -> bool:
    return (
        isinstance(page, dict)
        and isinstance(page.get("kind"), str)
        and page["kind"] in Vault.KIND_DIRS
        and page["kind"] not in SKIP_KINDS
        and isinstance(page.get("id"), str)
        and is_page_id(page["id"])
        and (isinstance(page.get("text"), str) or page.get("deleted") is True)
        and (page.get("base") is None or bool(_HASH.fullmatch(str(page.get("base")))))
    )


def _outcome(local: str | None, text: str, base: str | None) -> tuple[str, str]:
    """(what happens, the text the page then holds) for `text` arriving over `local` (None: no
    page): the one rule of the module doc."""
    if local is None:
        return "new", text
    here = digest(local)
    if here == digest(text):
        return "same", local
    if here == base:
        return "overwrite", sync_resolve.with_props(text, sync_resolve.props_of(local))
    return "conflict", local


def apply(
    vault: Vault,
    state: dict,
    tomb: tombstone.Tombstone,
    page: dict,
    *,
    signer: str,
    when: datetime,
) -> str:
    """Put one arrived page in the vault; "new", "overwrite", "same", "conflict" (a copy was
    written beside the page), "refused" (it holds forgotten text, or a secret, or is too big) or
    "bad" (not a page)."""
    if not _valid(page):
        return "bad"
    kind, page_id = page["kind"], page["id"]
    path = vault.path_for(kind, page_id)
    if page.get("deleted"):
        return _apply_deleted(vault, state, path, page_key(kind, page_id), page.get("base"))
    text = page["text"]
    if sync_resolve.forgotten(tomb, path.relative_to(vault.root).as_posix(), text):
        return "refused"
    exists, outcome = path.is_file(), []

    def change(local: str) -> str:
        what, new = _outcome(local if exists else None, text, page.get("base"))
        outcome.append(what)
        return new

    try:
        vault.update_text(path, change)
        if outcome[-1] == "conflict":
            _write_copy(vault, path, text, signer, when)
    except VaultError as e:
        if e.code in ("invalid_argument", "secret_detected"):
            return "refused"
        raise
    if outcome[-1] != "conflict":
        _settle(state, page_key(kind, page_id), path, digest(text))
    return outcome[-1]


def _apply_deleted(vault: Vault, state: dict, path: Path, key: str, base: str | None) -> str:
    """A deletion that arrived: "deleted" (the page had the sender's `base` text and is gone, in
    the next commit), "same" (it was not here), or "kept" (it was changed here: it stays and goes
    back to the sender as a page, since its hash is no longer the agreed one)."""
    local = _read(path) if path.is_file() else None
    if local is not None and digest(local) != base:
        if key in state["pages"]:
            state["pages"][key]["k"] = None  # not agreed: it goes back to the sender as a page
        return "kept"
    try:
        if local is not None:
            vault.remove(path)
    except VaultError as e:
        if e.code == "invalid_argument":
            return "refused"
        raise
    state["pages"].pop(key, None)
    state["deleted"].pop(key, None)
    return "same" if local is None else "deleted"


def _write_copy(vault: Vault, path: Path, text: str, signer: str, when: datetime) -> Path:
    """The incoming `text` as `<id>.sync-conflict-<date>-<time>-<device>.md` beside `path`
    (Syncthing's spelling, which `sync_copies.find` reads). The name comes from the bundle, so a
    repeat after a crash writes the same file."""
    who = signer[:7].upper()
    for i in range(COPY_TRIES):
        stamp = (when + timedelta(seconds=i)).strftime("%Y%m%d-%H%M%S")
        copy = path.with_name(f"{path.stem}.sync-conflict-{stamp}-{who}.md")
        held = _read(copy) if copy.exists() else None
        if held is None:
            vault.write_text(copy, text)
            return copy
        if held == text:
            return copy
    raise VaultError("invalid_argument", f"No free name for a conflict copy of {path.name}.")
