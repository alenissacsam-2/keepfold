"""The move to the rooms layout: `keepfold vault move-to-rooms` renames the kind folders into the
numbered room folders (`concepts/` to `4-knowledge/concepts/`) and stamps the vault `rooms-1`.
Page ids, links and events do not change; the index is rebuilt after. Opt-in, and a dry run
unless `apply`.

Order, each step journaled in `.keepfold/layout-move.json` so a stopped run resumes:
a backup zip, the `.gitignore` line for the new chat folder (checked with git), one rename per
folder, the Obsidian bases and settings, path-qualified links (`[[people/x]]` -> `[[x]]`, which
resolve by name in either layout), and last the format stamp (layout `rooms-1`, format 2).
Until the stamp flips, code reads both layouts and writes the old one, so a half-moved vault
works. `undo` renames back, restores the saved settings and sets the old stamp. The journal keeps
no page text, only the bytes of small config files (bases, `.obsidian/*.json`).
"""

from __future__ import annotations

import contextlib
import copy
import json
import os
import re
import shutil
import socket
import sys
import time
from pathlib import Path

from keepfold import vault_format
from keepfold.vault import CHAT_ARCHIVE, Vault, VaultError, _born

JOURNAL = ".keepfold/layout-move.json"
CRASH_ENV = "KEEPFOLD_LAYOUT_CRASH_AFTER"
MESSAGE, UNDO_MESSAGE = "keepfold: rooms layout", "keepfold: back to the old layout"
OBSIDIAN = ("app.json", "daily-notes.json", "templates.json", "bookmarks.json", "graph.json")
TRIES, BACKOFF = 6, 0.1  # a folder held open (Obsidian, Explorer) is retried for ~6 s
CLOSE = "Close Obsidian and any Explorer window or terminal open in {what}, then run it again."
# legacy folder -> room folder, chats included (the archive keeps its place in episodes)
PAIRS = [
    *((Vault.KIND_DIRS[k], room) for k, room in Vault.ROOM_DIRS.items()),
    (CHAT_ARCHIVE, Vault.ROOM_CHATS),
]
_LINK_FOLDERS = "|".join(re.escape(d) for d, _ in sorted(PAIRS, key=lambda p: -len(p[0])))
PATH_LINK = re.compile(rf"^(?:{_LINK_FOLDERS})/(?P<id>[a-z0-9][a-z0-9.-]*)(?P<rest>[#|^].*)?$")


class Blocked(VaultError):
    """A folder is held open by another program; the run stopped and a rerun resumes."""

    def __init__(self, what: str):
        super().__init__("blocked", f"{what} is in use. " + CLOSE.format(what=what))


def _crash(k: int) -> None:
    """The crash matrix: KEEPFOLD_LAYOUT_CRASH_AFTER=k ends the process after step k."""
    if os.environ.get(CRASH_ENV) == str(k):
        sys.stderr.write(f"CRASHPOINT {CRASH_ENV}={k}\n")
        sys.stderr.flush()
        os._exit(86)


# ---- the plan (names and counts only) -------------------------------------------------------


def _count(folder: Path) -> int:
    return sum(1 for _ in folder.rglob("*.md")) if folder.is_dir() else 0


def _base_pairs() -> list[tuple[str, str]]:
    from keepfold.vault_scaffold import BASES, bases

    return list(zip(BASES, bases(True), strict=True))


def _link_pages(root: Path):
    """The pages whose links are rewritten: every Markdown file in the kind folders of either
    layout (browse pages and raw files keep theirs)."""
    for old, new in PAIRS:
        for d in (old, new):
            yield from sorted((root / d).rglob("*.md")) if (root / d).is_dir() else ()


def bare_links(text: str) -> str:
    """`text` with each path-qualified link to a page folder as a bare id link, outside code:
    `[[people/ada|Ada]]` -> `[[ada|Ada]]`; the alias and `#heading` stay."""
    from keepfold import relink

    def fix(raw: str) -> str | None:
        m = PATH_LINK.match(raw.strip())
        return f"{m['id']}{m['rest'] or ''}" if m else None

    head, body = relink._parts(text)

    def head_link(m: re.Match) -> str:
        new = fix(m[1])
        return m[0] if new is None else f"[[{new}]]"

    def body_link(m: re.Match) -> str:
        new = fix(m["t"]) if m["t"] is not None else None
        return m[0] if new is None else f"[[{new}]]"

    return relink.LINK_RE.sub(head_link, head) + relink.TOKEN_RE.sub(body_link, body)


def plan(vault: Vault) -> dict:
    """What a move would do, from the vault as it is now: folders to rename with their page
    counts, bases and settings to change (names), links to rewrite (counts), pages that exist in
    both an old and a new folder, the vault's size and the space left for the backup. Reads only;
    never a page's text in the result."""
    root = vault.root
    renames = [
        {"from": old, "to": new, "pages": _count(root / old)}
        for old, new in PAIRS
        if (root / old).is_dir()
    ]
    both = sorted(
        f"{old}/{p.relative_to(root / old).as_posix()}"
        for old, new in PAIRS
        if (root / old).is_dir() and (root / new).is_dir()
        for p in (root / old).rglob("*")
        if p.is_file() and (root / new / p.relative_to(root / old)).exists()
    )
    links = 0
    for p in _link_pages(root):
        text = p.read_bytes().decode("utf-8", "replace")
        if "[[" in text and bare_links(text) != text:
            links += 1
    size = sum(f.stat().st_size for f in root.rglob("*") if f.is_file() and ".git" not in f.parts)
    from keepfold import backup

    where = backup.folder(root)
    while not where.exists():
        where = where.parent
    free = shutil.disk_usage(where).free
    return {
        "renames": renames,
        "pages": sum(r["pages"] for r in renames),
        "bases": [old for old, _ in _base_pairs() if (root / old).is_file()],
        "settings": [f".obsidian/{n}" for n in OBSIDIAN if (root / ".obsidian" / n).is_file()],
        "pages_with_path_links": links,
        "in_both_folders": both,
        "vault_bytes": size,
        "free_bytes": free,
    }


# ---- the journal ----------------------------------------------------------------------------


class _Journal:
    """`.keepfold/layout-move.json`: the backup's name, the steps done and the original bytes of
    the small config files a step changed (for undo). Written through the vault."""

    def __init__(self, vault: Vault):
        self.vault, self.path = vault, vault.root / JOURNAL
        self.data = {"v": 1, "backup": None, "done": [], "originals": {}, "state": "moving"}
        if self.path.is_file():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))

    @property
    def exists(self) -> bool:
        return self.path.is_file()

    def save(self) -> None:
        self.vault.write_text(self.path, json.dumps(self.data, indent=1))

    def step(self, name: str, do, k: list[int]) -> None:
        """Run `do()` unless `name` is done; journal it, then the crash point."""
        k[0] += 1
        if name not in self.data["done"]:
            do()
            self.data["done"].append(name)
            self.save()
        _crash(k[0])

    def keep(self, rel: str) -> None:
        """Save the original of config file `rel` once, before a step changes it."""
        p = self.vault.root / rel
        if rel not in self.data["originals"] and p.is_file():
            self.data["originals"][rel] = p.read_bytes().decode("utf-8")
            self.save()


# ---- the steps ------------------------------------------------------------------------------


def _replace(old: Path, new: Path) -> None:
    """os.replace with backoff on PermissionError; Blocked when a program keeps it open."""
    for attempt in range(TRIES):
        try:
            os.replace(old, new)
            return
        except PermissionError:
            pass
        if attempt < TRIES - 1:
            time.sleep(BACKOFF * 2**attempt)
    raise Blocked(old.as_posix())


def _rmdirs(folder: Path) -> None:
    """Remove `folder` and its empty subfolders, bottom up; a folder that holds a file stays."""
    for d in sorted((p for p in folder.rglob("*") if p.is_dir()), reverse=True):
        with contextlib.suppress(OSError):
            d.rmdir()
    with contextlib.suppress(OSError):
        folder.rmdir()


def _merge(vault: Vault, old: Path, new: Path, kept: list[str]) -> None:
    """Both folders exist (a sync straggler, a page a newer tool wrote): move `old`'s files into
    `new` one by one; a file whose name `new` holds with other bytes stays and is reported."""
    for f in sorted(p for p in old.rglob("*") if p.is_file()):
        dst = new / f.relative_to(old)
        try:
            vault.move(f, dst)
        except VaultError:
            kept.append(f.relative_to(vault.root).as_posix())
        except PermissionError as e:
            raise Blocked(old.as_posix()) from e
    _rmdirs(old)


def _rename(vault: Vault, old_rel: str, new_rel: str, kept: list[str]) -> None:
    """One folder: renamed when only the old one is there, merged when both are, nothing when
    the old one is gone (this step ran before). Done under the vault lock."""
    old, new = vault.root / old_rel, vault.root / new_rel
    if not old.is_dir():
        return
    with vault.lock():
        if new.exists():
            _merge(vault, old, new, kept)
        else:
            new.parent.mkdir(parents=True, exist_ok=True)
            _replace(old, new)
    _bump(vault)


def _bump(vault: Vault) -> None:
    """Tell this and other processes pages moved (the index rescans)."""
    from keepfold.vault import handle

    handle._CHANGES[vault.root] = handle._CHANGES.get(vault.root, 0) + 1
    handle._bump(vault.root)


def _ignore_chats(vault: Vault) -> None:
    """The chat folder's .gitignore line first, checked by git when there is a repo: a chat page
    must never reach a commit. Abort (VaultError) when git does not ignore it."""
    from keepfold import session
    from keepfold.vault_scaffold import ROOM_CHAT_IGNORE

    ignore = vault.root / ".gitignore"
    old = ignore.read_bytes().decode("utf-8") if ignore.is_file() else ""
    if ROOM_CHAT_IGNORE not in old.splitlines():
        sep = "" if old.endswith("\n") or not old else "\n"
        vault.write_text(ignore, old + sep + ROOM_CHAT_IGNORE + "\n")
    probe = ("check-ignore", "-q", Vault.ROOM_CHATS + "/x.md")
    if (
        (vault.root / ".git").exists()
        and session.git_exe()
        and session._git(vault.root, *probe).returncode
    ):
        raise VaultError(
            "invalid_argument", f"git does not ignore {Vault.ROOM_CHATS}/; nothing was moved."
        )


def _map_folder(value: str, to_rooms: bool) -> str:
    """`value` with a leading folder name mapped between the layouts (`notes/x.md` ->
    `8-episodes/notes/x.md`); other strings come back as they are."""
    for a, b in sorted(PAIRS if to_rooms else [(r, o) for o, r in PAIRS], key=lambda p: -len(p[0])):
        if value == a or value.startswith(a + "/"):
            return b + value[len(a) :]
    return value


def _walk_values(node, to_rooms: bool):
    """`node` (parsed JSON) with every string value that is or starts with a folder mapped; keys
    are left alone, and so is everything else."""
    if isinstance(node, str):
        return _map_folder(node, to_rooms)
    if isinstance(node, list):
        return [_walk_values(x, to_rooms) for x in node]
    if isinstance(node, dict):
        return {k: _walk_values(v, to_rooms) for k, v in node.items()}
    return node


def _base_text(text: str, to_rooms: bool) -> str:
    return re.sub(
        r'inFolder\("([^"]+)"\)',
        lambda m: f'inFolder("{_map_folder(m[1], to_rooms)}")',
        text,
    )


def _move_bases(vault: Vault, journal: _Journal, to_rooms: bool = True) -> None:
    for old, new in _base_pairs():
        src, dst = (old, new) if to_rooms else (new, old)
        s, d = vault.root / src, vault.root / dst
        if not s.is_file():
            continue
        journal.keep(src)
        if not d.exists():
            text = journal.data["originals"].get(old) if not to_rooms else None
            text = text or _base_text(s.read_bytes().decode("utf-8"), to_rooms)
            d.parent.mkdir(parents=True, exist_ok=True)
            vault.write_text(d, text)
        vault.remove(s)
    _rmdirs(vault.root / "views")  # only when empty


def _upgrade_colors(graph, to_rooms: bool) -> None:
    """The graph's colour groups in the other layout's queries, only when they are exactly the
    set Keepfold wrote for this one (the user's own groups are kept)."""
    from keepfold.vault_scaffold import color_groups

    if not isinstance(graph, dict):
        return
    have = [g.get("query") for g in graph.get("colorGroups") or [] if isinstance(g, dict)]
    if have == [q for q, _ in color_groups(not to_rooms)]:
        graph["colorGroups"] = [
            {"query": q, "color": {"a": 1, "rgb": int(h, 16)}} for q, h in color_groups(to_rooms)
        ]


def _settings(vault: Vault, journal: _Journal, to_rooms: bool = True) -> None:
    """Obsidian's folder settings and bookmarks: string values naming a moved folder are mapped
    (workspace and plugin files are never touched); the graph's colour groups are upgraded only
    when they are exactly the set Keepfold wrote."""
    for name in OBSIDIAN:
        rel = f".obsidian/{name}"
        p = vault.root / rel
        if not p.is_file():
            continue
        journal.keep(rel)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue  # not ours to fix: left as it is
        new = _walk_values(data, to_rooms)
        if name == "graph.json":
            _upgrade_colors(new, to_rooms)
        if new != data:
            was = journal.data["originals"].get(
                rel
            )  # undo: the very bytes, when nothing else moved
            same = not to_rooms and was is not None and json.loads(was) == new
            vault.write_text(p, was if same else json.dumps(new, indent=2) + "\n")


def _rewrite_links(vault: Vault) -> int:
    """Path-qualified links to bare ids, through the vault (a page edited meanwhile is reread)."""
    n = 0
    for p in _link_pages(vault.root):
        text = p.read_bytes().decode("utf-8", "replace")
        if "[[" in text and bare_links(text) != text and vault.update_text(p, bare_links):
            n += 1
    return n


# ---- the run --------------------------------------------------------------------------------


def _marker(vault: Vault, stamp: dict, backup_name: str | None) -> dict:
    """The stamp with a `migrating` marker, so other Keepfold processes read the vault as
    `upgrading` (read-only) for the seconds the folders move."""
    pid = os.getpid()
    return {
        **stamp,
        "migrating": {
            "pid": pid,
            "host": socket.gethostname(),
            "born": _born(pid),
            "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "backup": backup_name,
            "layout": "rooms-1",
        },
    }


def _check(vault: Vault, journal: _Journal, undo: bool) -> None:
    st = vault_format.state(vault.root)
    if st.status not in ("current", "needs_upgrade") and "migrating" not in st.stamp:
        raise VaultError("read_only", st.detail)
    rooms = vault_format.layout(vault.root) == vault_format.ROOMS_LAYOUT
    if undo and not rooms and not journal.exists:
        raise VaultError("invalid_argument", "This vault is not in the rooms layout.")
    if not undo and rooms and journal.data["state"] != "moving":
        raise VaultError("invalid_argument", "This vault is already in the rooms layout.")


def leftover(vault: Vault) -> int:
    """Pages still in an old kind folder (a synced device or an older Keepfold wrote them there
    after a move); a move run again takes them into the room folders."""
    return sum(_count(vault.root / old) for old, _ in PAIRS)


def run(vault: Vault, *, apply: bool = False, undo: bool = False) -> dict:
    """Plan (and with `apply`, do) the move to rooms, or (`undo`) back. A dry run when not
    `apply`. Returns the plan, plus on apply {"backup", "kept", "links", "undo"}. VaultError:
    `read_only`, `invalid_argument`, `busy` (a chat import runs), `blocked` (a folder is open in
    another program: close it and run again; the partial state is valid)."""
    from keepfold import chat_import

    journal = _Journal(vault)
    if not undo and journal.data["state"] == "done" and leftover(vault):
        journal.data.update(state="moving", done=[], backup=None)  # a tidy-up run: same steps again
    _check(vault, journal, undo)
    if not apply:
        return {**plan(vault), "dry_run": True}
    with vault.job_lock(chat_import.LOCK, 5, chat_import.BUSY):
        return _undo(vault, journal) if undo else _move(vault, journal)


def _move(vault: Vault, journal: _Journal) -> dict:
    from keepfold import backup

    if not (vault.root / vault_format.STAMP).exists():
        vault_format.write_stamp(vault)  # the stamp keeps the vault's id; the move only edits it
    tracked = _tracked_pairs(vault)  # before anything moves: the index holds the old paths
    if journal.data["backup"] is None:
        journal.data["backup"] = backup.backup(vault.root, reason="migrate").name
        journal.save()  # no step runs before a backup exists
    kept: list[str] = []
    k = [0]
    stamp = copy.deepcopy(vault_format.state(vault.root).stamp)
    links = [0]
    try:
        with vault_format.migrating(vault), vault.lock():
            vault_format.save(vault, _marker(vault, stamp, journal.data["backup"]))
            journal.step("gitignore", lambda: _ignore_chats(vault), k)
            for old, new in PAIRS:
                journal.step(f"rename:{old}", lambda o=old, n=new: _rename(vault, o, n, kept), k)
            journal.step("bases", lambda: _move_bases(vault, journal), k)
            _rmdirs(vault.root / "archive")  # the chats' parent, once nothing else is in it
            journal.step("settings", lambda: _settings(vault, journal), k)
            journal.step("links", lambda: links.__setitem__(0, _rewrite_links(vault)), k)
            _finish(vault, journal, stamp)
    except BaseException:
        _clear_marker(vault)
        raise
    _after(vault, MESSAGE, tracked)
    return {
        "backup": journal.data["backup"],
        "kept": kept,
        "links": links[0],
        "undo": "keepfold vault move-to-rooms --undo --apply",
    }


def _finish(vault: Vault, journal: _Journal, stamp: dict) -> None:
    """The stamp, last: layout rooms-1 and format 2, the marker gone, a `change` event."""
    from keepfold.events import EventLog

    new = vault_format.with_layout(stamp, vault_format.ROOMS_LAYOUT)
    new.pop("migrating", None)
    if stamp.get("layout") != new["layout"]:  # a run stopped after the stamp has it already
        EventLog(vault).append(
            session="cli",
            kind="change",
            source="tutor",
            fields={
                "payload": {
                    "note": "layout",
                    "layout": new["layout"],
                    "backup": journal.data["backup"],
                }
            },
        )
    vault_format.save(vault, new)
    journal.data["state"] = "done"
    journal.save()


def _undo(vault: Vault, journal: _Journal) -> dict:
    """Back to the old layout: folders renamed back (merged where both exist), bases and settings
    restored from the journal, the old stamp. Links stay bare (they resolve by name there too)."""
    kept: list[str] = []
    stamp = copy.deepcopy(vault_format.state(vault.root).stamp)
    tracked = _tracked_pairs(vault, rooms=True)
    try:
        with vault_format.migrating(vault), vault.lock():
            vault_format.save(vault, _marker(vault, stamp, journal.data["backup"]))
            for old, new in PAIRS:
                _rename(vault, new, old, kept)
            _move_bases(vault, journal, to_rooms=False)
            _settings(vault, journal, to_rooms=False)
            back = vault_format.with_layout(stamp, None)
            back.pop("migrating", None)
            vault_format.save(vault, back)
            vault.remove(vault.root / JOURNAL)
    except BaseException:
        _clear_marker(vault)
        raise
    _after(vault, UNDO_MESSAGE, tracked)
    return {"backup": journal.data["backup"], "kept": kept, "links": 0, "undo": ""}


def _clear_marker(vault: Vault) -> None:
    """A run that stopped with an error leaves no `migrating` marker (a crash does: the next run
    takes it over)."""
    stamp = copy.deepcopy(vault_format.state(vault.root).stamp)
    if "migrating" in stamp:
        stamp.pop("migrating")
        with vault_format.migrating(vault), vault.lock():
            vault_format.save(vault, stamp)


def _tracked_pairs(vault: Vault, rooms: bool = False) -> list[str]:
    """The paths a commit of the move names: each folder pair where git tracks files in the side
    the move starts from, both bases' paths when tracked, and the files the move rewrites."""
    from keepfold import session

    root = vault.root
    if not (root / ".git").exists() or not session.git_exe():
        return []
    tracked = set(session._gitz(root, "ls-files", "-z").stdout.split("\0"))

    def under(d: str) -> list[str]:
        return [t for t in tracked if t == d or t.startswith(d + "/")]

    out: list[str] = []
    for old, new in PAIRS:
        src, dst = (new, old) if rooms else (old, new)
        if files := under(src):
            # the tracked files by name: a pathspec of a folder that is gone matches no deletion
            out += [*sorted(files), dst]
    out += [b for pair in _base_pairs() for b in pair if under(pair[1] if rooms else pair[0])]
    out += [f".obsidian/{n}" for n in OBSIDIAN if f".obsidian/{n}" in tracked]
    return [*dict.fromkeys(out), ".gitignore", "index.md", ".keepfold/format.json", "events"]


def _after(vault: Vault, message: str, paths: list[str]) -> None:
    """One git commit over `paths` (the moved folders, so renames are detected), then index.md
    and a rescan. No commit when git is off, the folder is no repo, or git is busy: the move
    itself is done."""
    from datetime import datetime

    from keepfold import session
    from keepfold.dashboard.files import write_index
    from keepfold.session.commits import _commit_paths

    with contextlib.suppress(VaultError, OSError):  # a map that will not build is no failed move
        write_index(vault, now=datetime.now())
    root = vault.root
    if paths and session.git_choice()[0] and not session.git_busy(root):
        tracked = set(session._gitz(root, "ls-files", "-z").stdout.split("\0"))
        spec = [
            s
            for s in paths
            if (root / s).exists() or s in tracked or any(t.startswith(s + "/") for t in tracked)
        ]
        _commit_paths(str(root), spec, message)
    _bump(vault)
