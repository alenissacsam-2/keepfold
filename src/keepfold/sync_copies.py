"""Conflict copies a sync tool leaves beside a file two devices changed (Syncthing, OneDrive,
Dropbox, Google Drive's and Explorer's "name (1)"): `original` names the file a copy stands for,
`find` lists a vault's copies for `keepfold doctor`, `keepfold lint` and the Review card. The
event log reads its copies itself (events._merged). `sync_service` names the sync service a vault
folder sits in, and `offline` counts its cloud placeholders (Windows; "not checked" elsewhere)."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Container
from pathlib import Path

from keepfold.vault import PRIVATE_BROWSE_DIR

# Syncthing: <name>.sync-conflict-<YYYYMMDD>-<HHMMSS>-<device id: 7 of A-Z, 0-9>.<ext>
_SYNCTHING = re.compile(
    r"(?P<stem>.+?)\.sync-conflict-\d{8}-\d{6}-[A-Z0-9]{7}(?P<ext>\.[^.]*)?", re.IGNORECASE
)
# Dropbox: <name> (conflicted copy <YYYY-MM-DD>).<ext>, <name> (<Device>'s conflicted copy ...)
_DROPBOX = re.compile(
    r"(?P<stem>.+?) \((?:[^()]*['’]s )?conflicted copy(?: \d{4}-\d\d-\d\d)?"
    r"(?: \(\d+\))?\)(?P<ext>\.[^.]*)?",
    re.IGNORECASE,
)
# OneDrive: <name>-<COMPUTERNAME>.<ext>, maybe -<n> after it. The computer name (15 at most)
# holds an upper-case letter, as Windows shows it; page ids are all lower case, so a page's
# own hyphens never read as one.
_PC = re.compile(r"(?=[^.]*[A-Z])[A-Za-z0-9-]{1,15}(?:-\d{1,3})?")
# Google Drive and Explorer: <name> (1).<ext>; like OneDrive's, a copy only beside its original
_NUMBERED = re.compile(r"(?P<stem>.+) \(\d{1,3}\)")


def original(name: str, siblings: Container[str] = ()) -> str | None:
    """The file name a sync conflict copy called `name` stands for, or None when it is not
    one. A OneDrive or numbered name counts only when that file is among `siblings` (the names
    in its folder): `<name>-<PC>` and `<name> (1)` alone are ordinary names too."""
    for rx in (_SYNCTHING, _DROPBOX):
        if m := rx.fullmatch(name):
            return m["stem"] + (m["ext"] or "")
    stem, ext = os.path.splitext(name)
    if (m := _NUMBERED.fullmatch(stem)) and m["stem"] + ext in siblings:
        return m["stem"] + ext
    i = stem.find("-")
    while i > 0:
        if _PC.fullmatch(stem[i + 1 :]) and stem[:i] + ext in siblings:
            return stem[:i] + ext
        i = stem.find("-", i + 1)
    return None


def find(root: Path) -> list[tuple[str, str]]:
    """(copy, original) vault-relative paths, `/`-separated and sorted, of every conflict copy
    under `root`: pages, events, me/ files, anything but dot folders (.keepfold's internals,
    .git) and browse/private/, which is never read or listed."""
    root = Path(root)
    private = os.path.normcase(os.path.join(root, *PRIVATE_BROWSE_DIR.split("/")))
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [
            n
            for n in dirs
            if not n.startswith(".") and os.path.normcase(os.path.join(d, n)) != private
        ]
        names = set(files)
        rel = Path(d).relative_to(root).as_posix()
        pre = "" if rel == "." else rel + "/"
        out += [(pre + n, pre + o) for n in files if (o := original(n, names)) is not None]
    return sorted(out)


# casefolded path text -> the sync service (doctor, init, the wizard and forget all read it)
MARKS = {
    "onedrive": "OneDrive",
    "dropbox": "Dropbox",
    "google drive": "Google Drive",
    "googledrive": "Google Drive",
    "my drive": "Google Drive",
    "icloud": "iCloud",
    "clouddocs": "iCloud",
    "pcloud": "pCloud",
    "nextcloud": "Nextcloud",
    "syncthing": "Syncthing",
}
# short names that only count as a whole folder name ("box" is in "sandbox", "mega" in "omega")
FOLDER_MARKS = {"box": "Box", "box sync": "Box", "mega": "MEGA", "megasync": "MEGA"}
# a sync root's own marker in an ancestor folder: Syncthing's .stfolder; Dropbox's .dropbox file
# and .dropbox.cache folder (a home folder's .dropbox is Dropbox's settings folder, not a root)
ANCESTOR_MARKS = (
    (".stfolder", "Syncthing", None),
    (".dropbox.cache", "Dropbox", None),
    (".dropbox", "Dropbox", "file"),
)
# Windows cloud files (OneDrive Files On-Demand and other cfapi providers): pinned, unpinned,
# recall on open, recall on data access; any on the vault folder means it is in a sync root
SYNC_ATTRS = 0x80000 | 0x100000 | 0x40000 | 0x400000
OFFLINE_ATTRS = 0x1000 | 0x40000 | 0x400000  # offline, recall on open or on data access
CLOUD = "cloud sync"  # the service when only the folder's attributes tell


def attributes(p) -> int:
    """Windows file attributes of a path or os.DirEntry, never following a reparse point (a
    placeholder is one; its stat never downloads it); 0 elsewhere or when it cannot be read."""
    try:
        st = (
            p.stat(follow_symlinks=False)
            if isinstance(p, os.DirEntry)
            else os.stat(p, follow_symlinks=False)
        )
    except OSError:
        return 0
    return getattr(st, "st_file_attributes", 0)


def can_check_attributes() -> bool:
    """Placeholder attributes exist only on Windows; elsewhere they are "not checked"."""
    return sys.platform == "win32"


def sync_service(root: Path) -> str | None:
    """The sync service the vault folder `root` sits in, or None: what `placed_in` finds, or a
    conflict copy in the vault (`find`: a walk of it)."""
    return placed_in(root) or next(
        (svc for copy, _ in find(Path(root).resolve()) if (svc := _copy_service(copy))), None
    )


def placed_in(root: Path) -> str | None:
    """The sync service the folder `root` is placed in, from its place alone (no walk of it): a
    known name in its path (MARKS, FOLDER_MARKS), under a OneDrive folder the environment names,
    an ancestor that is a Syncthing or Dropbox root, ~/Documents or ~/Desktop under iCloud
    Desktop & Documents (macOS), or cloud-file attributes on the folder (Windows)."""
    root = Path(root).resolve()
    text = str(root).casefold()
    if svc := next((s for m, s in MARKS.items() if m in text), None):
        return svc
    if svc := next(
        (FOLDER_MARKS[n.casefold()] for n in root.parts if n.casefold() in FOLDER_MARKS), None
    ):
        return svc
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        base = os.environ.get(var)
        if base and root.is_relative_to(Path(base).resolve()):
            return "OneDrive"
    for d in (root, *root.parents):
        for name, svc, kind in ANCESTOR_MARKS:
            if (d / name).is_file() if kind == "file" else (d / name).is_dir():
                return svc
    if sys.platform == "darwin" and _in_icloud_documents(root):
        return "iCloud (Desktop & Documents)"
    return CLOUD if attributes(root) & SYNC_ATTRS else None


def _copy_service(copy: str) -> str | None:
    """The service a conflict copy's name belongs to. A numbered copy (`name (1)`) is what
    Explorer makes too, so it names none."""
    name = copy.rpartition("/")[2]
    if _SYNCTHING.fullmatch(name):
        return "Syncthing"
    if _DROPBOX.fullmatch(name):
        return "Dropbox"
    return None if _NUMBERED.fullmatch(os.path.splitext(name)[0]) else "OneDrive"


def _in_icloud_documents(root: Path) -> bool:
    """macOS syncs ~/Documents and ~/Desktop to iCloud when Desktop & Documents is on (iCloud
    Drive then has a Documents folder), though the vault's path never says iCloud."""
    home = Path.home()
    return (
        home / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Documents"
    ).is_dir() and any(root.is_relative_to((home / d).resolve()) for d in ("Documents", "Desktop"))


def _files(root: Path):
    """Entries of the pages and event files (.md, .jsonl) under `root`, walked as `find` walks:
    no dot folders, no browse/private/."""
    root = Path(root)
    private = os.path.normcase(os.path.join(root, *PRIVATE_BROWSE_DIR.split("/")))
    todo = [str(root)]
    while todo:
        try:
            with os.scandir(todo.pop()) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            if e.is_dir(follow_symlinks=False):
                if os.path.normcase(e.path) != private:
                    todo.append(e.path)
            elif e.name.endswith((".md", ".jsonl")):
                yield e


def offline(root: Path) -> int | None:
    """How many pages and event files (.md, .jsonl) under `root` are cloud placeholders not on
    this PC now (OFFLINE_ATTRS: reading one downloads it, or fails offline); None where the
    attributes cannot be checked."""
    if not can_check_attributes():
        return None
    return sum(bool(attributes(e) & OFFLINE_ATTRS) for e in _files(root))


_READABLE: dict[str, dict[str, tuple]] = {}  # root -> path -> ((size, mtime_ns), readable)


def unreadable(root: Path) -> int:
    """How many pages and event files cannot be read as UTF-8 text (a read error or a broken
    encoding). Placeholders are skipped, never opened (`offline` counts them). A stat-only walk:
    only a file new or changed (size, mtime) since the last call in this process is decoded."""
    old, new, n = _READABLE.get(str(root), {}), {}, 0
    for e in _files(root):
        if can_check_attributes() and attributes(e) & OFFLINE_ATTRS:
            continue
        try:
            st = e.stat()
            sig = (st.st_size, st.st_mtime_ns)
        except OSError:
            n += 1
            continue
        hit = old.get(e.path)
        if hit is None or hit[0] != sig:
            try:
                with open(e.path, "rb") as f:
                    f.read().decode("utf-8")
                hit = (sig, True)
            except OSError, UnicodeDecodeError:
                hit = (sig, False)
        new[e.path] = hit
        n += not hit[1]
    _READABLE[str(root)] = new
    return n


def find_visible(vault) -> tuple[list[tuple[str, str]], int]:
    """(`find`'s copies a report may name, how many it may not): a private page's copies are
    counted, never named. Private as the index has it: the copy's or the original's own front
    matter or folder (relink._hidden: `private: true`, people pages, browse/private/), or an
    original under a private subject (planner.hidden: a private domain, area or concept)."""
    from keepfold import planner
    from keepfold.catalog import Catalog
    from keepfold.relink import _hidden

    found = find(vault.root)
    if not found:
        return [], 0
    hide = planner.hidden(vault, Catalog.load(vault))

    def private(rel: str) -> bool:
        p = vault.root / rel
        try:
            return (
                p.suffix == ".md"
                and p.is_file()
                and _hidden(vault.root, p, p.read_bytes().decode("utf-8", errors="replace"))
            )
        except OSError:
            return True

    shown = [
        (c, o) for c, o in found if Path(o).stem not in hide and not private(c) and not private(o)
    ]
    return shown, len(found) - len(shown)
