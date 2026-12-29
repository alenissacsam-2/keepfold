"""The vault's git commits: the repo status, the paths a commit may take, the check that withholds a
file that looks like it holds a key, and the commit of one session's own files (other changes go
in a commit of their own first)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from keepfold.events import EventLog
from keepfold.vault import CHAT_ARCHIVE, Vault, VaultError, secret_pattern

from . import git_run, ownership

__all__ = (
    "git_busy",
    "unmerged_paths",
    "_status_paths",
    "_rel",
    "_commit_paths",
    "_stat",
    "_unchanged",
    "SCAN_MAX_BYTES",
    "_withhold_secrets",
    "_snapshot_changes",
    "_find_commit",
    "_commit",
    "_commit_session",
    "secret_pattern",
)


log = logging.getLogger("keepfold.session")  # one name for the whole package, as before the split


def git_busy(root: Path) -> str | None:
    """Why the vault repo must not take a commit now (an unfinished revert/merge/cherry-pick
    or unmerged files), else None."""
    heads = ("REVERT_HEAD", "MERGE_HEAD", "CHERRY_PICK_HEAD")
    paths = git_run._git(root, "rev-parse", *(a for h in heads for a in ("--git-path", h))).stdout
    for head, p in zip(heads, paths.splitlines(), strict=False):
        if (root / p).exists():
            return f"{head} exists"
    unmerged = unmerged_paths(root)
    return f"unmerged files: {', '.join(unmerged)}" if unmerged else None


def unmerged_paths(root: Path) -> list[str]:
    """The vault repo's files with unresolved merge conflicts, sorted."""
    out = git_run._git(root, "diff", "--name-only", "-z", "--diff-filter=U").stdout
    return sorted(set(filter(None, out.split("\0"))))


def _status_paths(out: str) -> list[str]:
    """Repo-relative paths in `git status --porcelain -z` output, both sides of a rename."""
    parts, paths, i = out.split("\0"), [], 0
    while i < len(parts):
        entry, i = parts[i], i + 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if ("R" in entry[:2] or "C" in entry[:2]) and i < len(parts):
            paths.append(parts[i])  # the rename's source
            i += 1
    return paths


def _rel(vault: Vault, paths) -> set[str]:
    return {
        Path(p).relative_to(vault.root).as_posix()
        for p in paths
        if Path(p).is_relative_to(vault.root)
    }


def _commit_paths(top: str, paths: list[str], message: str) -> bool:
    """Stage and commit exactly `paths` (a pathspec commit leaves anything else in the index)."""
    if gone := [p for p in paths if not (Path(top) / p).exists()]:
        # a new file deleted since the snapshot (we run outside the lock) matches no
        # pathspec and would fail the whole add; a tracked one's deletion is committed
        tracked = set(git_run._gitz(top, "ls-files", "-z").stdout.split("\0"))
        paths = [p for p in paths if p not in gone or p in tracked]
        if not paths:
            return False
    spec = "\0".join(paths)
    for args in (("add", "-A"), ("commit", "-q", "-m", message)):
        r = git_run._gitz(top, *args, "--pathspec-from-file=-", "--pathspec-file-nul", input=spec)
        if r.returncode:
            log.warning("vault git %s failed: %s", args[0], r.stderr.strip())
            return False
    return True


def _stat(top: str, rel: str) -> tuple[int, int, int] | None:
    """(size, mtime_ns, file id) of a repo-relative path, None if missing. The file id catches
    an atomic replace (vault writes) even within one mtime tick; an in-place rewrite of the same
    size within one tick is not caught (accepted: hand editors replace or change the size)."""
    try:
        st = os.stat(Path(top) / rel)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns, st.st_ino


def _unchanged(top: str, paths: list[str], stats: dict[str, tuple | None]) -> list[str]:
    """`paths` whose stat still matches the locked snapshot; a file another writer changed
    since is left uncommitted for the commit of whoever owns it next."""
    keep = []
    for rel in paths:
        if _stat(top, rel) == stats[rel]:
            keep.append(rel)
        else:
            log.debug("vault commit left %s for a later commit: it changed after the snapshot", rel)
    return keep


SCAN_MAX_BYTES = 1 << 20  # larger files (exports, media) are not scanned


def _withhold_secrets(top: str, paths: list[str], withheld: list[str]) -> list[str]:
    """Drop from `paths` (repo-relative) each file that looks like it holds a key, so it
    stays uncommitted; only the files about to be committed are read, never the whole vault.
    Each drop is logged and added to `withheld` as "<path>: <pattern>", never the secret."""
    keep = []
    for rel in paths:
        p = Path(top) / rel
        try:
            hit = (
                p.is_file()
                and p.stat().st_size <= SCAN_MAX_BYTES
                and secret_pattern(p.read_bytes().decode("utf-8", errors="ignore"))
            )
        except OSError:
            hit = None
        if hit:
            withheld.append(f"{rel}: {hit}")
            log.warning(
                "vault commit left %s uncommitted: it matches secret pattern %s; "
                "remove the key and close again",
                rel,
                hit,
            )
        else:
            keep.append(rel)
    return keep


def _snapshot_changes(
    vault: Vault, top: str, pre: str, *, mine, exclude, before: str | None, keep_private: bool
) -> tuple[list[str], list[str], dict] | None:
    """Under the vault lock: (the changed paths that are `mine`, the other changed paths to commit
    first, a stat key per path), or None when nothing changed. `top` and `pre` are the repo's top
    folder and the vault's prefix in it (`_repo`). Only `git status` runs here: each git process
    takes ~0.8 s to start on Windows, and writers wait 5 s for the lock. See `_commit`."""
    from keepfold.browse.forget import PRIVATE_IGNORE

    status = git_run._gitz(top, "status", "--porcelain", "-z", "--untracked-files=all")
    # A private browse page still in the index (staged, or tracked before the ignore
    # line) is never committed; `untrack_private` takes it out of the index. With
    # `git.private_browsing` on, the owner chose to commit it like any other page.
    # Nor is a page in the chat archive, even with its .gitignore line missing
    changed = [
        c
        for c in _status_paths(status.stdout)
        if (keep_private or not c.startswith(pre + PRIVATE_IGNORE))
        and not c.startswith(tuple(f"{pre}{d}/" for d in (CHAT_ARCHIVE, Vault.ROOM_CHATS)))
    ]
    if status.returncode or not changed:
        return None
    ours, other = changed, []
    if mine is not None:
        keys = {pre + r for r in _rel(vault, mine)}
        skip = {pre + r for r in _rel(vault, exclude)}
        ours = [c for c in changed if c in keys]
        other = [c for c in changed if c not in keys and c not in skip] if before else []
    return ours, other, {c: _stat(top, c) for c in ours + other}


def _repo(vault: Vault) -> tuple[str, str] | None:
    """(the repo's top folder, the vault's prefix in it) from one git call, or None when the vault
    is not in a repo."""
    r = git_run._gitz(vault.root, "rev-parse", "--show-toplevel", "--show-prefix")
    if r.returncode:
        return None
    top, _, pre = r.stdout.strip("\n").partition("\n")
    return top.strip(), pre.strip()


def _find_commit(top: str, message: str) -> str | None:
    """The newest commit with exactly `message`: HEAD may already be another process's later one."""
    shas = git_run._gitz(top, "log", "-z", "-n", "20", "--format=%H %B").stdout.split("\0")
    return next((h for h, _, b in (s.partition(" ") for s in shas) if b.strip() == message), None)


def _commit(
    vault: Vault,
    message: str,
    mine=None,
    *,
    before: str | None = None,
    exclude=(),
    withheld: list[str] | None = None,
) -> str | None:
    """Commit in the vault repo. With `mine` (vault file paths), only those of them that
    changed go in, and every other change, less `exclude`, first gets its own commit `before`
    (with no `before` it stays uncommitted); with no `mine`, every change goes in. A changed
    file that matches a secret pattern stays uncommitted and is named in `withheld`. Returns
    the `message` commit, or None if git is off in settings, not a repo, none of ours changed,
    a revert/merge is in progress, or git failed."""
    withheld = [] if withheld is None else withheld
    enabled, keep_private = git_run.git_choice()
    # git off is the owner's choice (no history; an existing .git is left as it is); `_repo`'s
    # git call needs no lock: it reads no page
    if not enabled or (repo := _repo(vault)) is None:
        return None
    top, pre = repo
    with vault.lock():
        snapshot = _snapshot_changes(
            vault, top, pre, mine=mine, exclude=exclude, before=before, keep_private=keep_private
        )
    if snapshot is None:
        return None
    if busy := git_busy(vault.root):  # a revert or merge in progress: git would refuse anyway
        log.warning("vault commit skipped (%s); finish or abort it in git first", busy)
        return None
    ours, other, stats = snapshot
    # The lock covered only `git status` and the path lists; the scan, add and commit run
    # on those exact paths outside it, so other writers never wait on git. A file another
    # writer changed meanwhile (its stat differs from the snapshot's) is dropped right before
    # the add and stays modified for its owner's next commit, so this commit never holds
    # another session's text and `undo` stays per session. The window left is the few ms
    # between that re-stat and git reading the file. A revert or merge begun meanwhile makes
    # git refuse the pathspec commit, and a second commit's index.lock fails the add or
    # commit: either way a logged warning and None.
    ours = _withhold_secrets(top, ours, withheld)
    other = _withhold_secrets(top, other, withheld)
    if (other := _unchanged(top, other, stats)) and not _commit_paths(top, other, before):
        return None
    ours = _unchanged(top, ours, stats)
    if not ours or not _commit_paths(top, ours, message):
        return None
    return _find_commit(top, message)


def _commit_session(
    vault: Vault,
    evlog: EventLog,
    sid: str,
    mode: str,
    *,
    mark: int,
    withheld: list[str] | None = None,
) -> str | None:
    """Commit what this session wrote: the files this process wrote since `mark` plus what its
    events show. Other changes (hand edits, CLI writes, other processes) go in a commit of
    their own first, so `keepfold undo <sid>` never touches them; files other still-open
    sessions own are left for those sessions' own commits."""
    events = list(evlog.iter_events())
    owned = ownership._owned(vault, events)
    # what each open session's process wrote with no change event naming it (its lease)
    for s, ps in ownership.leases(vault).items():
        owned.setdefault(s, set()).update(vault.root / p for p in ps)
    closed = {e.get("session") for e in events if e.get("kind") == "close"}
    others = set().union(*(ps for s, ps in owned.items() if s != sid and s not in closed))
    commit = _commit(
        vault,
        f"keepfold: session {sid} {mode}",
        owned.get(sid, set()) | vault.wrote_since(mark),
        before=f"keepfold: other changes before session {sid}",
        exclude=others,
        withheld=withheld,
    )
    try:  # closed sessions leave the lease file; a failure here never fails the close
        with vault.lock():
            if (held := ownership.leases(vault)).keys() & (closed | {sid}):
                ownership._write_leases(
                    vault, {s: p for s, p in held.items() if s not in closed | {sid}}
                )
    except (VaultError, OSError) as e:
        log.warning("session lease not cleared: %s", e)
    return commit
