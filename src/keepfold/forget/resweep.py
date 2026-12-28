"""The ledger applied again (`reapply`) to a vault that may hold what it took: a restored backup,
another device's files. `reapply_due` is the periodic pass and `sweep_synced` the one for a
process that is not the app. One sweep at a time per vault (a lock file)."""

from __future__ import annotations

import logging
import threading
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

from keepfold import seams, tombstone
from keepfold.vault import Vault, VaultError

from . import applied, chat_stores, scope, scrub, stores, sweep

log = logging.getLogger(__package__)  # keepfold.forget, whichever submodule logs

__all__ = (
    "SWEEP_LOCK",
    "_Gone",
    "_forgotten_pages",
    "_drop_pages",
    "_drop_lines",
    "_drop_chats_left",
    "reapply",
    "reapply_due",
    "_reapply_due",
    "sweep_synced",
)


SWEEP_LOCK = ".keepfold/redact-sweep.lock"  # `sweep_synced`: one sweep at a time per vault


class _Gone:
    """A tombstone standing in for `_walk`'s regex: `sub` redacts page text (a phrase never runs
    across a newline, so a `---` or a bullet stays) and `search` tells. A string that is an id
    is redacted too when it is a forgotten page's id or holds a forgotten phrase."""

    def __init__(self, tomb: tombstone.Tombstone, chat: bool):
        self.tomb, self.chat = tomb, chat

    def sub(self, _mark: str, s: str) -> str:
        """`s` with the forgotten text redacted."""
        return self.tomb.redact(s, self.chat, lines=True)

    def search(self, s: str) -> bool:
        """Does `s` hold forgotten text?"""
        return self.sub(scrub.MARK, s) != s


def _forgotten_pages(vault: Vault, tomb: tombstone.Tombstone) -> Iterator[tuple[str, Path]]:
    """(kind, path) of each page file the ledger says was forgotten."""
    root = vault.root
    for kind in vault.KIND_DIRS:
        for d in vault.dirs(kind):
            for p in sorted((root / d).glob("*.md")):
                if kind not in scope.NOT_PAGES and tomb.page(p.relative_to(root).as_posix()):
                    yield kind, p


def _drop_pages(vault: Vault, tomb: tombstone.Tombstone, out: Counter) -> None:
    """Delete each forgotten page, a person's voice samples and drafts with it."""
    from keepfold import people, relink

    for kind, p in _forgotten_pages(vault, tomb):
        if kind == "person":
            out.update(people.drop_voice(vault, people.PREFIX + vault.read_path(p).id))
        out["page"] += vault.remove(p)
        if kind == "person":
            relink.apply(vault, relink.people_fixes(vault))


def _drop_lines(vault: Vault, tomb: tombstone.Tombstone, out: Counter) -> None:
    """Drop each claim line the ledger says was forgotten."""
    from keepfold import claims

    for r in claims.rows(vault):
        if tomb.claim(r["page"], r["id"]):
            vault.update_text(
                vault.path_for("me", r["page"]),
                lambda t, r=r: claims.drop(t, r["page"], r["id"])[0],
                scan=False,  # it only removes a line
            )
            out["lines"] += 1


def _drop_chats_left(vault: Vault, tomb: tombstone.Tombstone, out: Counter) -> None:
    """Delete each transcript Keepfold keeps of a chat the ledger says was forgotten: a forget
    that stopped before it got to them leaves them (their text is swept in any case)."""
    gone = []
    for key, _ in chat_stores._transcripts():
        source, _, cid = key.partition(":")
        if tomb.chat(source, cid):
            gone.append({"source": source, "chat_id": cid})
    if gone:
        out["chats"] += chat_stores._drop_chats(vault, gone)


def reapply(vault: Vault, tomb: tombstone.Tombstone | None = None) -> dict:
    """The ledger applied again to a vault that may still hold what it took (a restored backup,
    another device's files): pages a forget took, the chat transcripts it deleted and claim lines
    it dropped go again, each
    forgotten phrase is swept from the stores a forget sweeps (`_walk`), and the index
    store and vectors are scrubbed again. Counts; nothing to do with an empty ledger. A forget
    under a key this device lacks cannot be applied (its fingerprints cannot be told); the rest
    is, so one lost key never stops the others. The AI apps' rules files are left alone: a
    restore's folder is not the vault they point at."""
    seams.check(vault.root, "write")
    tomb = tomb or tombstone.of(tombstone.ledger(vault))
    if not tomb:
        return {}
    out = Counter()
    _drop_pages(vault, tomb, out)
    _drop_lines(vault, tomb, out)
    _drop_chats_left(vault, tomb, out)
    # the pages whose id holds a forgotten phrase get the id a forget on another device gave them
    moves = sweep._moves(vault, lambda i: tomb.holds(i), lambda i: tomb.holds(i, chat=True))
    pat, chat_pat = _Gone(tomb, False), _Gone(tomb, True)
    if moves:
        pat, chat_pat = sweep._Renaming(pat, moves), sweep._Renaming(chat_pat, moves)
    gone = sweep._Targets(pat, chat_pat, frozenset(), None, None, moves)

    def event(ev):
        if moves and not (isinstance(ev, dict) and ev.get("kind") == tombstone.KIND):
            # the new ids first: the ledger redacts an id that holds a phrase
            ev = scrub._scrub(ev, sweep._Renaming(None, moves), frozenset(), scrub.FOLD)
        return tomb.event(ev) if isinstance(ev, dict) else tomb.redact(ev)

    out.update(sweep._walk(vault, event, gone))
    fin = stores._finish(vault, mark=False, full=True, build=False)  # a restore changed files
    fin.pop("index_left")
    fin.pop("index").release()  # the file closed (opened again on use): a restore moves this folder
    return {k: n for k, n in (out + Counter(fin)).items() if n}


def reapply_due(vault: Vault) -> dict:
    """`reapply` when the ledger holds events this device neither wrote nor applied (another
    device's forget, synced in): the app's periodic pass, through `run_due`. Counts; {} when
    there is none. An event under a key this device lacks waits (it is not marked applied, and
    does not start a sweep by itself); the ones under keys it has are applied now. One sweep
    at a time per vault (a lock file): a caller that finds another sweeping, the app and an MCP
    server for one, skips it cleanly with {}."""
    try:
        with vault.job_lock(SWEEP_LOCK, 0.2, "another sweep runs"):
            return _reapply_due(vault)
    except VaultError as e:
        if e.code == "busy":
            return {}
        raise


def _reapply_due(vault: Vault) -> dict:
    evs = tombstone.ledger(vault)
    tomb = tombstone.of(evs)
    done = set(applied._applied()[1].get(str(vault.root)) or [])
    # not the ids of a forget this process is running (`tombstone.PENDING`): its own sweep marks
    # them when it ends, and a pass that runs meanwhile must not do it early
    ready = ({e["id"] for e in evs} - done) & tombstone.applicable(evs, tomb) - set(
        tombstone.PENDING.get(vault.root, ())
    )
    if not ready:
        return {}
    out = reapply(vault, tomb)
    applied.mark_applied(vault, ready)
    if tomb.missing:
        log.warning(
            "forget: this device lacks the key(s) %s, so what was forgotten under them "
            "is not applied here",
            ", ".join(sorted(tomb.missing)),
        )
    return out


def sweep_synced(vault: Vault, wait: bool = True) -> threading.Thread | dict:
    """`reapply_due` for a process that is not the app (a CLI command, an MCP server), which
    would otherwise never sweep a ledger another device synced in; the vault's own commit
    afterwards. Never raises: a failed sweep is logged and the next pass tries again. `wait`
    False: in a daemon thread (the MCP server's start must not wait for it); the thread."""

    def run() -> dict:
        # a Vault of its own: the caller's (the MCP server's) `written` map holds the live
        # session's files, which this commit must never take. `reapply_due` takes the sweep lock:
        # servers that start together skip it when another holds it.
        own = Vault(vault.root)
        try:
            out = reapply_due(own)
            if out and own.writes:
                from keepfold import session

                session._commit(own, "keepfold: forget (synced)", own.wrote_since(0))
            return out
        except Exception as e:  # noqa: BLE001 - a sweep is never worth a crash
            log.warning("forget: the synced forgets were not applied (%s)", e)
            return {}

    if wait:
        return run()
    t = threading.Thread(target=run, name="keepfold-forget-sweep", daemon=True)
    t.start()
    return t
