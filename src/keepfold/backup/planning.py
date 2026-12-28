"""What one backup takes: the file walk of the vault, the folders and files left out (caches, locks,
the zip itself, and with `private=False` the private data), the SQLite stores SQLite's own backup
copies, the private pages, and the free-space check."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import cachedir, localstate, quarantine
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault

from . import paths

__all__ = (
    "DBS",
    "VECTOR_DBS",
    "_dbs",
    "private_files",
    "private_words",
    "without_words",
    "OWN_TEXT",
    "_walk",
    "_git_files",
    "_size",
    "_Plan",
    "_exclusions",
    "_plan",
    "_check_space",
    "public_events",
)


# store.PATH, vectors.CACHE and semantic.CACHE (not imported: numpy is slow to load), and the
# night ledger (night.ledger.PATH: ids, hashes and counts only, so --no-private keeps it)
DBS = (
    ".keepfold/browse/store.db",
    ".keepfold/browse/vectors-private.db",
    ".keepfold/vectors.db",
    paths.CHAT_STATE,
    ".keepfold/night.sqlite",
)

VECTOR_DBS = (".keepfold/browse/vectors-private.db", ".keepfold/vectors.db")
RECALL_LOG = ".keepfold/recall-log.jsonl"  # recall_log.FILE


def _dbs(root: Path) -> list[str]:
    """DBS with every search model's copy of a vector store that exists (semantic.store_rel's
    `<name>-<tag>.db`, found by name: semantic loads numpy)."""
    return [
        *DBS,
        *(
            f"{d.rpartition('/')[0]}/{p.name}"
            for d in VECTOR_DBS
            for p in sorted(cachedir.at(root, d).parent.glob(f"{d[:-3].rpartition('/')[2]}-*.db"))
        ),
    ]


def db_source(root: Path, db: Path) -> Path:
    """Where the store `db` (a vault path from the plan) is now: in the vault, in this
    device's cache folder, or in its state folder (keepfold.localstate). The zip keeps the
    vault path, so a restore brings it back to the vault, from where it moves out at the next
    open."""
    rel = db.relative_to(root).as_posix()
    own = localstate.is_state(rel.removeprefix(localstate.PREFIX))
    return localstate.at(root, rel) if own else cachedir.at(root, rel)


def private_files(root: Path) -> set[Path]:
    """The private pages of the vault at `root` (`ask.private_pages`: `vault.is_private`, or
    under a private subject) and the raw files private resources name as their source."""
    from keepfold import ask
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    v = Vault(root)
    pages = ask.private_pages(v, Index(v, Catalog.load(v))).values()
    return {(root / path).resolve() for path, _ in pages} | {
        (root / str(n["fields"]["source"])).resolve() for _, n in pages if n["fields"].get("source")
    }


# Keepfold's own text files and folders: they quote the names of what the learner studied, so a
# --no-private zip drops their lines that name a private subject (`without_words`)
OWN_TEXT = ("log.md", "Today.md", "inbox.md", "index.md", RECALL_LOG)
OWN_DIRS = (*Vault.dirs("session"), *Vault.dirs("rollup"))
MIN_WORD = (
    3  # shortcut: a shorter id or title would drop most lines; the event log still strips them
)


def private_words(root: Path, hide: set[str]) -> tuple[str, ...]:
    """The ids of the hidden subjects and the ids and titles of the private pages of `root`,
    lower-cased: what a line of Keepfold's own files must not carry into a --no-private zip."""
    from keepfold import ask
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    v = Vault(root)
    pages = ask.private_pages(v, Index(v, Catalog.load(v))).items()
    words = {*hide, *(i for i, _ in pages), *(str(n["title"]) for _, (_, n) in pages)}
    return tuple(sorted(w.casefold() for w in words if len(w) >= MIN_WORD))


def without_words(data: bytes, words: tuple[str, ...]) -> bytes:
    """`data` (a text file) without the lines that hold one of `words` (lower-case)."""
    text = data.decode("utf-8", "replace")
    keep = (
        ln for ln in text.splitlines(keepends=True) if not any(w in ln.casefold() for w in words)
    )
    return "".join(keep).encode("utf-8")


# the event fields that hold the learner's words (event_checks.TEXT_LIMITS and payload)
EVENT_TEXT = ("question", "answer_key", "learner_answer", "summary", "payload")


def public_events(data: bytes, hide: set[str] | frozenset[str]) -> bytes:
    """An event log with the words of every event about a hidden subject (`planner.hidden`) taken
    out; the events stay, as levels fold over them. A line that is not JSON is dropped (reads skip
    it anyway, and it could hold anything)."""
    out = []
    for line in data.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        about = [ev.get("object"), ev.get("problem"), *(ev.get("also") or [])]
        ids = [str(a).partition(":")[2] for a in about if a]
        if hide.intersection(
            [*ids, *(ev.get("mistakes") or []), *(ev.get("targets_mistakes") or [])]
        ):
            payload = ev.get("payload")
            ev = {k: v for k, v in ev.items() if k not in EVENT_TEXT}
            if isinstance(payload, dict) and "kind" in payload:
                ev["payload"] = {"kind": payload["kind"]}
        out.append(json.dumps(ev, ensure_ascii=False, separators=(",", ":")))
    return "".join(f"{line}\n" for line in out).encode()


def _walk(top: Path, skip_dirs, skip_files):
    for dirpath, dirnames, filenames in os.walk(top):
        d = Path(dirpath)
        dirnames[:] = [n for n in dirnames if d / n not in skip_dirs]
        for name in filenames:
            p = d / name
            if p not in skip_files and p.suffix != ".tmp":
                yield p


def _git_files(git: Path, skip_dirs, skip_files):
    # git's *.lock files are transient (maintenance makes and removes them while we copy)
    return (p for p in _walk(git, skip_dirs, skip_files) if p.suffix != ".lock")


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:  # gone since the walk
        return 0


@dataclass
class _Plan:
    """What one backup puts in its zip and what it leaves out."""

    root: Path
    private: bool
    with_chats: bool
    dest: Path
    skip_dirs: set[Path]
    skip_files: set[Path]
    files: list[Path]
    dbs: list[Path]
    # (file, zip member) of what lives outside the vault and is zipped as a plain file
    extra: list[tuple[Path, str]] = field(default_factory=list)

    @property
    def git(self) -> Path:
        return self.root / ".git"

    @property
    def gitignore(self) -> Path:
        return self.root / ".gitignore"

    def git_files(self):
        return _git_files(self.git, self.skip_dirs, self.skip_files)


def _exclusions(
    root: Path, private: bool, dest: Path, tmp: Path
) -> tuple[set[Path], set[Path], list[Path]]:
    """(folders, files, SQLite stores) of `root` that a backup handles apart from the plain file
    walk: what it leaves out (caches, locks, the zip itself, and with `private` False the private
    data) and the stores that SQLite's own backup copies."""
    browse = root / ".keepfold" / "browse"
    git, kf = root / ".git", root / ".keepfold"
    # vectors: f32 search caches; folds: fold checkpoints (question text, rebuilt by a refold)
    skip_dirs = {
        kf / "backups",
        browse / "chat",
        kf / "vectors",
        kf / "folds",
        root / paths.SEALED_DIR,
        *(() if private else (git, browse, root / PRIVATE_BROWSE_DIR)),
    }
    every = _dbs(root)
    # search caches, never zipped: a live SQLite file plus its WAL is no consistent copy, and a
    # zip made before a forget keeps the forgotten text. Literals: index_store.DB_FILE (+ .bad-<ts>
    # copies) and index.SNAPSHOT, not imported here, as for DBS
    caches = {kf / n for n in ("index.db", "index.db-wal", "index.db-shm", "index-snapshot.json")}
    caches |= set(kf.glob("index.db.bad-*"))
    dbs = [
        root / d
        for d in every
        if private or not ((root / d).is_relative_to(browse) or d == paths.CHAT_STATE)
    ]
    skip_files = {
        tmp,
        dest,
        root / ".keepfold" / "lock",
        root / ".keepfold" / "dashboard.html",
        browse / "lock",
        browse / "token",
        *caches,
        *(() if private else (kf / "private-contra.json",)),  # nli.PRIVATE_FILE
        *(Path(f"{root / db}{s}") for db in every for s in ("", "-wal", "-shm")),
        *(() if private else private_files(root)),
        *quarantine.found(root),
    }
    if localstate.state_dir(root):  # a leftover at the old path is merged at the next start
        skip_files.add(kf / "recall-log.jsonl")  # (the plan zips the one in the state folder)
    return skip_dirs, skip_files, dbs


def _plan(root: Path, private: bool, with_chats: bool, dest: Path, tmp: Path) -> _Plan:
    """Decide what the backup of `root` takes (walks the vault once)."""
    skip_dirs, skip_files, dbs = _exclusions(root, private, dest, tmp)
    git, gitignore = root / ".git", root / ".gitignore"
    files = list(_walk(root, skip_dirs | {git}, skip_files | {gitignore}))
    mine = localstate.at(root, RECALL_LOG)
    extra = [(mine, RECALL_LOG)] if mine != root / RECALL_LOG and mine.is_file() else []
    return _Plan(root, private, with_chats, dest, skip_dirs, skip_files, files, dbs, extra)


def _check_space(dest_dir: Path, plan: _Plan) -> None:
    """Refuse when `dest_dir` has less free space than twice the size of what is to be zipped."""
    dbs = [db_source(plan.root, db) for db in plan.dbs]
    sizes = [
        *plan.files,
        plan.gitignore,
        *dbs,
        *(p for p, _ in plan.extra),
        *(plan.git_files() if plan.private else ()),
    ]
    need = 2 * sum(map(_size, sizes))
    if (free := shutil.disk_usage(dest_dir).free) < need:
        raise paths._refuse(
            f"Not enough free space to back up: {dest_dir} has {free >> 20:,} MB free "
            f"and a backup needs twice the vault's size ({need >> 20:,} MB). Free "
            "some space, or set backup.folder to a folder on another drive."
        )
