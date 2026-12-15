"""Vault parsing and safe writes: lock, atomic replace, ID and path checks, secret scan.

This is the only module that touches vault files (SPEC §4, CLAUDE.md).
"""

from __future__ import annotations

import copy
import errno
import functools
import io
import itertools
import json
import logging
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePath

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from keepfold import atomic, index_ro, prefetch, seams, vault_format
from keepfold.atomic import REPLACE_TRIES
from keepfold.pids import alive as _pid_alive  # session.py and tests use the old name
from keepfold.secret_rules import SECRET_RES  # noqa: F401  (re-exported)

log = logging.getLogger(__name__)

ID_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,80}$")
# The private browse folder, vault-relative: kept from Claude, git and the index.
PRIVATE_BROWSE_DIR = "browse/private"
# C5: imported AI chat pages (resources), vault-relative; git-ignored, read like resources/
CHAT_ARCHIVE = "archive/chats"

# SPEC §15a.2: fields marked * per kind. TOOL_PROPS are written only by set_tool_props.
SET_FIELD_WHITELIST = {
    "problem": {"status", "solved_on"},
    "assessment": {"date", "outcome", "score", "summary"},
    "application": {"status", "min_cgpa", "branches", "max_backlogs"},
    "track": {"current_day", "status", "deadline", "summary"},
    "resource": {"status", "summary", "url"},
    "note": {"summary"},
    "project": {"status", "summary"},
    "decision": {"status", "summary", "review_on"},
    "loop": {"status", "due", "summary", "blocker"},  # blocker: R08, "" clears an intention's
}
TOOL_PROPS = {"keepfold_status", "keepfold_next"}
ENUMS = {
    ("problem", "status"): {"todo", "attempted", "solved"},
    # taken: the test is done and the result is not out yet; only pending counts as coming up
    ("assessment", "outcome"): {"pending", "taken", "pass", "fail", "unknown"},
    # planner.STAGES in order (interview: the rounds), then the two that end an application
    ("application", "status"): {
        "applied",
        "oa",
        "interview",
        "offer",
        "accepted",
        "joining_letter",
        "rejected",
        "withdrawn",
    },
    # phase4-wiki.md §2, §2a
    ("resource", "resource_type"): {"book", "paper", "course", "video", "repo", "article", "other"},
    ("resource", "status"): {"queued", "reading", "done", "reference"},
    ("note", "note_type"): {"fleeting", "literature", "permanent", "structure"},
    ("project", "status"): {"idea", "active", "paused", "shipped", "archived"},
    ("decision", "status"): {"proposed", "accepted", "superseded", "retired"},
    ("loop", "status"): {"open", "done", "dropped"},
    ("loop", "loop_type"): {"commitment", "question", "idea"},
    # a study plan or sprint; done or dropped leaves the plans and the deadlines
    ("track", "status"): {"active", "done", "dropped"},
}

# path -> ((ino, mtime_ns, size), fields, body): in-process only, so re-reads skip the YAML parse.
# shortcut: a same-size in-place rewrite within one mtime tick is missed (FAT: 2 s ticks).
_PARSED: dict[Path, tuple[tuple[int, ...], CommentedMap, str]] = {}
# Oldest first (dict order; a hit moves its page to the end). Over the cap, an insert drops the
# oldest. Measured on gen_vault pages: ~11 KB a cached page (10,000 of them: +108 MB private), so
# 5,000 keeps the cache near 55 MB. Read-only walks do not fill it (they read the store).
_PARSED_MAX = 5_000
_CHANGES: dict[Path, int] = {}  # vault root -> Vault.changes()


def _bump(root: Path) -> None:
    """R56: tell other processes a page (or an event: they are files outside `.keepfold/` too)
    was written or removed, for the brain's result cache (keepfold.prefetch.marker reads the
    file). Where `_CHANGES` is this process's own count, this one is every process's: a fixed
    8 bytes, so it never grows. A vault with no `.keepfold/` yet has no brain to tell."""
    try:
        fd = os.open(
            root / prefetch.WRITES, os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600
        )
    except OSError:
        return
    try:
        os.write(fd, os.urandom(8))
    except OSError:
        pass
    finally:
        os.close(fd)


def _remember(path: Path, hit: tuple) -> None:
    """`hit` as the newest entry of `_PARSED`; over `_PARSED_MAX` the oldest one leaves. One
    leaves, not down to the cap: dashboard._snapshot_parses seeds more, and takes them out."""
    _PARSED.pop(path, None)
    _PARSED[path] = hit
    if len(_PARSED) > _PARSED_MAX:
        try:
            del _PARSED[next(iter(_PARSED))]
        except StopIteration, KeyError, RuntimeError:  # another thread changed it: next time
            pass


# A stored `fields` holding a time of day: the YAML loader reads an unquoted one as a datetime,
# whose str() is not the ISO text JSON keeps, so that page is read from its file
_TIMESTAMP_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d")


def _store_lookup(root: Path, con):
    """An `iter_notes` `snap` over the read-only connection `con` to `.keepfold/index.db`: a
    page whose stat (mtime_ns, size) still equals its row's, a settled row (confirmed) that
    holds its text, and no time of day in its fields comes from the store, its values JSON
    (plain dicts and lists, a date its ISO text). Anything else gives None, and the file is
    read: a page edited outside Keepfold, a new one, a private marker, a racy stat.

    The rows of one kind come in one query (`index_ro.page_rows`), when the first page of that
    kind asks; a walk goes kind by kind, so only the latest kind's rows are held."""
    prefix, held = str(root) + os.sep, {"kind": None, "rows": {}}

    def look(path: Path, kind: str, stat) -> Note | None:
        try:
            if held["kind"] != kind:
                held["kind"], held["rows"] = kind, {}  # the old kind's rows go before the query
                held["rows"] = index_ro.page_rows(
                    con, kind, "browse/sites/" if kind == "browse" else None
                )
            s = str(path)
            rel = (
                s[len(prefix) :] if s.startswith(prefix) else path.relative_to(root).as_posix()
            ).replace(os.sep, "/")
            r = held["rows"].get(rel)
            if (
                r is None
                or (r[0], r[1]) != tuple(stat)
                or r[2] != path.stem
                or _TIMESTAMP_RE.search(r[3])
            ):
                return None
            fields = json.loads(r[3])
        except sqlite3.Error, ValueError, TypeError:  # a store being rebuilt, a thread clash
            return None
        return Note(path, kind, path.stem, fields, r[4] or "") if isinstance(fields, dict) else None

    return look


def read_notes(vault, kind: str | None = None) -> Iterator[Note]:
    """`vault.iter_notes(kind)` for a caller that only reads the notes it gets (never writes one
    back): from the search store while a page is unchanged, so a walk of a big vault parses
    nothing and fills no `_PARSED`. Another object with `iter_notes` (home's cache) serves its
    own."""
    if isinstance(vault, Vault):
        return vault.iter_notes(kind, readonly=True)
    return vault.iter_notes(kind)


# called with (root, path) after every write or removal `_track` sees; keepfold.index_store adds
# one, so a page written here is read again by the next `sync` without a stat scan
on_track: list[Callable[[Path, Path], None]] = []

HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
UNCHECKED_RE = re.compile(r"^\s*[-*] \[ \] ")
CHECKED_RE = re.compile(r"^\s*[-*] \[[xX]\] ")

LOCK_STALE_S = 120
# lock tokens this process holds now: a lock file with this pid and another token is one it
# failed to delete (Windows refuses while another process reads it), so never a live holder
_HELD: set[str] = set()
_SEQ = itertools.count()
# a token's "born" and the holder's start time read later may differ by this much: born is
# written to the second, and ps's etime (macOS) counts whole seconds
_BORN_TOL_S = 3
# Windows creation times never move; /proc's and ps's are now-relative and shift with a clock step
_FIXED_START = os.name == "nt"


def in_temp_folder(p: Path | str) -> bool:
    """Whether `p` lies inside the system temp folder (path parts, not a string prefix;
    case-insensitive on Windows). Windows can empty that folder at any time."""
    try:
        t, q = Path(tempfile.gettempdir()).resolve().parts, Path(p).resolve().parts
    except OSError:
        return False
    if os.name == "nt":
        t, q = tuple(x.casefold() for x in t), tuple(x.casefold() for x in q)
    return q[: len(t)] == t


def sqlite_ro_uri(p: PurePath) -> str:
    """A read-only SQLite URI for `p`. SQLite rejects a URI authority, so a UNC path (a share,
    or a mapped drive after resolve()) keeps an empty one: file:////server/share/..."""
    u = p.as_uri()
    return ("file:////" + u[len("file://") :] if not u.startswith("file:///") else u) + "?mode=ro"


class VaultError(Exception):
    """A vault failure with a tool error code from docs/tools.md."""

    def __init__(self, code: str, message: str, did_you_mean: list[str] | None = None):
        super().__init__(message)
        self.code = code
        self.did_you_mean = did_you_mean


def invalid(msg: str) -> VaultError:
    return VaultError("invalid_argument", msg)


# Size caps (G23). One event line is at most 256 KiB of UTF-8 JSON; one page at most 1 MiB.
# The page cap guards tool and agent writes; importers of the owner's own exports pass cap=False.
MAX_EVENT_BYTES = 256 * 1024
MAX_PAGE_BYTES = 1024 * 1024


def disk_full(e: OSError) -> VaultError | None:
    """A VaultError("disk_full") when `e` is a full-disk failure (ENOSPC; Windows 39 and 112),
    else None."""
    if e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112):
        return VaultError(
            "disk_full",
            "The disk holding the notes folder is full. Free some "
            "space and try again. Nothing was changed.",
        )
    return None


def check_page_size(text: str, old: str | None = None) -> None:
    """Refuse a page over MAX_PAGE_BYTES. A page already over the cap may still shrink or stay
    the same size, so an old big page is never locked out of a small edit."""
    n = len(text.encode("utf-8"))
    if n > MAX_PAGE_BYTES and (old is None or n > len(old.encode("utf-8"))):
        raise invalid(
            f"The page is {n // 1024} KB; the limit is {MAX_PAGE_BYTES // 1024} KB; "
            "split it into several pages."
        )


def vault_dir(path: Path | None) -> Path:
    """A command's vault folder: `path` (--vault, KEEPFOLD_VAULT), else config.yaml's `vault:`.
    The CLI and `keepfold mcp` (which skips the CLI) share it."""
    from keepfold import taint  # stdlib only at import; it imports this module lazily

    if path is None and (v := taint.config().get("vault")):
        path = Path(v)
    if path is None:
        raise VaultError(
            "invalid_argument",
            "No vault set; run `keepfold app` (or `keepfold "
            "setup` in a terminal) to set Keepfold up, or pass --vault PATH or set "
            "KEEPFOLD_VAULT.",
        )
    if not Path(path).is_dir():
        raise VaultError(
            "invalid_argument",
            f"The vault folder {path} does not exist; run `keepfold init <path>`.",
        )
    return Path(path)


def check_day(name: str, value) -> None:
    """B10: YYYY-MM-DD and a real day, or the exam clock silently skips the note."""
    try:
        ok = bool(
            isinstance(value, str)
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
            and date.fromisoformat(value)
        )
    except ValueError:
        ok = False
    if not ok:
        raise invalid(f"{name} must be a date like 2026-11-30.")


@dataclass
class Note:
    path: Path
    kind: str
    id: str
    fields: CommentedMap
    body: str


TRUTHY = {"true", "yes", "y", "on", "1"}


def truthy(v) -> bool:
    """A frontmatter flag set in any truthy form a person might type: true, yes, y, on, 1
    (any case, quoted or not)."""
    return v is True or str(v).strip().casefold() in TRUTHY


def is_private(note: Note) -> bool:
    # v5 PHASE4 V4: people pages are private unless their frontmatter says `private: false`
    p = note.fields.get("private")
    return truthy(p) or (note.kind == "person" and p is not False)


def secret_pattern(text: str) -> str | None:
    """The first SECRET_RES pattern `text` matches (the regex, never the match), or None."""
    return next((rx.pattern for rx in SECRET_RES if rx.search(text)), None)


def scan_secrets(text: str) -> None:
    if secret_pattern(text):
        raise VaultError(
            "secret_detected",
            "The text looks like it holds a key or token; remove it and try again.",
        )


def _yaml() -> YAML:
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.width = 1_000_000  # never wrap
    return y


def _split(text: str) -> tuple[str, str, str, str] | None:
    """Split into (open fence, frontmatter, close fence, body), or None without frontmatter."""
    m = re.match(r"\ufeff?---[ \t]*(\r?\n)", text)  # an optional BOM stays in the open fence
    if not m:
        return None
    close = re.compile(r"^---[ \t]*(\r?\n|\Z)", re.M).search(text, m.end())
    if not close:
        raise ValueError("frontmatter fence is not closed")
    return text[: m.end()], text[m.end() : close.start()], close.group(0), text[close.end() :]


def _newline(text: str) -> str:
    return "\r\n" if text.split("\n", 1)[0].endswith("\r") else "\n"


_FLAT = re.compile(r'([A-Za-z_][\w-]*): ("(?:[^"\\]|\\.)*"|-?(?:0|[1-9][0-9]*)|true|false)')


def _flat_fm(fm: str) -> CommentedMap | None:
    """Flat `key: "json string" | int | true | false` lines (generated pages, sites._fm) read
    without ruamel, which took ~5 ms a page (R2-10: minutes for 20k site pages), to the values
    and types ruamel gives them; None for anything else."""
    out = CommentedMap()
    for line in fm.splitlines():
        m = _FLAT.fullmatch(line)
        if not m or m[1] in out:
            return None
        v = m[2]
        if v[0] == '"':
            try:
                out[m[1]] = DoubleQuotedScalarString(json.loads(v))
            except ValueError:  # an escape JSON lacks, such as \x41: ruamel reads it
                return None
        else:
            out[m[1]] = v == "true" if v in ("true", "false") else int(v)
    return out


# one loader per thread (a YAML is not thread-safe): building one per load (it scans ruamel's
# plug-in folder) was ~a quarter of a frontmatter's parse. Loads only; dumps build their own.
_LOADER = threading.local()


def _load(fm: str):
    y, _LOADER.y = getattr(_LOADER, "y", None) or _yaml(), None  # a load that raises drops it
    data = y.load(fm)
    y.doc_infos.clear()  # each load appends one; read only during that load
    _LOADER.y = y
    return data


def _load_fm(fm: str) -> CommentedMap:
    if (flat := _flat_fm(fm)) is not None:
        return flat
    data = _load(fm) if fm.strip() else CommentedMap()
    if data is None:
        return CommentedMap()
    if not isinstance(data, CommentedMap):
        raise ValueError("frontmatter is not a mapping")
    return data


OWN_PARSE_ERRORS = ("frontmatter fence is not closed", "frontmatter is not a mapping")


def parse_error(e: BaseException, skip: int = 1) -> str:
    """A parse error as its class and 1-based file line only, for logs and MCP errors: ruamel's
    text quotes the offending line, which may be private. `skip`: the lines before the YAML (a
    page's front matter starts after its `---` fence)."""
    mark = getattr(e, "problem_mark", None) or getattr(e, "context_mark", None)
    line = getattr(mark, "line", None)
    if str(e) in OWN_PARSE_ERRORS:  # _split/_load_fm's own words, which hold no note text
        return str(e)
    return type(e).__name__ + (f" at line {line + 1 + skip}" if line is not None else "")


def _dump_fm(data: CommentedMap, nl: str) -> str:
    buf = io.StringIO()
    _yaml().dump(data, buf)
    out = buf.getvalue()
    return out.replace("\n", nl) if nl != "\n" else out


def _to_yaml(value):
    """Plain Python values to the vault format: quoted strings, flow-style lists and maps."""
    if isinstance(value, str):
        return DoubleQuotedScalarString(value)
    if isinstance(value, (list, tuple)):
        seq = CommentedSeq(_to_yaml(v) for v in value)
        seq.fa.set_flow_style()
        return seq
    if isinstance(value, dict):
        m = CommentedMap((_to_yaml(k), _to_yaml(v)) for k, v in value.items())
        m.fa.set_flow_style()
        return m
    return value


def _section(lines: list[str], heading: str) -> tuple[int, int]:
    """Return [start, end) line indexes of the section under `heading` (text without #s)."""
    want = heading.lstrip("#").strip()
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line.rstrip("\r\n"))
        if m and m.group(2) == want:
            level = len(m.group(1))
            for j in range(i + 1, len(lines)):
                n = HEADING_RE.match(lines[j].rstrip("\r\n"))
                if n and len(n.group(1)) <= level:
                    return i + 1, j
            return i + 1, len(lines)
    raise VaultError(
        "invalid_argument", f"Heading '{want}' is not in the note; use an existing heading."
    )


def _touch(path: Path) -> None:
    try:
        path.read_bytes()
    except OSError:
        pass


def warm(paths: list[Path]) -> None:
    """Read files once in parallel before a sequential parse: the first open of a newly
    written file waits for the antivirus scan (~9 ms each here, R2-10), and scans overlap."""
    from concurrent.futures import ThreadPoolExecutor

    try:
        with ThreadPoolExecutor(16) as ex:
            list(ex.map(_touch, paths))
    except RuntimeError:  # an atexit flush: no new threads after interpreter shutdown; the
        pass  # warm-up is only a speed-up, the sequential parse that follows reads the files


def _etime_s(out: str) -> int | None:
    """Seconds in ps's etime output, `[[dd-]hh:]mm:ss`, or None when it is not that."""
    m = re.fullmatch(r"\s*(?:(?:(\d+)-)?(\d+):)?(\d+):(\d+)\s*", out)
    if not m:
        return None
    d, h, mm, ss = (int(g or 0) for g in m.groups())
    return ((d * 24 + h) * 60 + mm) * 60 + ss


def _pid_started(pid: int) -> float | None:
    """When process `pid` started (epoch seconds), or None when that cannot be read."""
    try:
        if sys.platform == "darwin":  # no /proc: ps's elapsed time is locale-free
            from keepfold._proc import NO_WINDOW

            secs = _etime_s(
                subprocess.run(
                    ["ps", "-o", "etime=", "-p", str(pid)],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    creationflags=NO_WINDOW,
                ).stdout
            )
            return None if secs is None else time.time() - secs
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = wintypes.HANDLE
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            t = [wintypes.FILETIME() for _ in range(4)]
            ok = k32.GetProcessTimes(wintypes.HANDLE(h), *map(ctypes.byref, t))
            k32.CloseHandle(wintypes.HANDLE(h))
            # creation time: 100 ns ticks since 1601
            return (
                (t[0].dwHighDateTime << 32 | t[0].dwLowDateTime) / 1e7 - 11644473600 if ok else None
            )
        # field 22 of /proc/<pid>/stat: clock ticks since boot; /proc/stat btime: the boot
        ticks = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
        boot = next(
            float(line.split()[1])
            for line in Path("/proc/stat").read_text().splitlines()
            if line.startswith("btime ")
        )
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (
        OSError,
        ValueError,
        IndexError,
        StopIteration,
        AttributeError,
        subprocess.SubprocessError,
    ):
        return None


@functools.cache
def _born(pid: int) -> float:
    """This process's start time for its lock tokens (keyed by pid, so a fork reads its own); 0
    when unknown."""
    return _pid_started(pid) or 0


def _holder_text(path: Path) -> str:
    """Why a lock file is held, for a person: the holder its "pid ts host born" token names, else
    just which file. shortcut: no process name (it needs more than the stdlib, and the token holds
    none); the pid and start time let Task Manager find it."""
    where = f"the lock file .keepfold/{path.name}"  # no full path: it reaches AI apps
    try:
        pid, ts, host, *rest = path.read_text(encoding="utf-8", errors="replace").split()
        started = time.strftime(
            "%Y-%m-%d %H:%M", time.localtime(float(rest[0]) or float(ts) if rest else float(ts))
        )
        who = f"process {int(pid)}" + ("" if host == socket.gethostname() else f" on {host}")
        where = f"{who} (started {started}), which holds {where}"
    except OSError, ValueError, IndexError:
        where = f"another program holds {where}"
    return (
        f"Keepfold cannot use the vault yet: {where}. Close the other Keepfold window or "
        "wait a minute, then try again. A lock left by a crash clears itself after a while."
    )


class Vault:
    KIND_DIRS = {
        "concept": "concepts",
        "area": "areas",
        "domain": "domains",
        "mistake": "mistakes",
        "problem": "problems",
        "assessment": "assessments",
        "application": "applications",
        "track": "tracks",
        "session": "sessions",
        "me": "me",
        "resource": "resources",
        "note": "notes",
        "project": "projects",
        "decision": "decisions",
        "journal": "journal",
        "loop": "loops",
        "person": "people",
        "browse": "browse",  # browse-brain.md §3: generated day pages; browse/private/ is not read
        "rollup": "rollups",  # keepfold.rollups: generated week, month and year pages
    }
    # more folders a kind's pages may sit in, read like its own; a new page goes to the main
    # folder unless create_note names one of these (keepfold.chat_archive)
    EXTRA_DIRS = {"resource": (CHAT_ARCHIVE,)}

    @classmethod
    def dirs(cls, kind: str) -> tuple[str, ...]:
        """A kind's folders, vault-relative: its own, then EXTRA_DIRS."""
        return (cls.KIND_DIRS[kind], *cls.EXTRA_DIRS.get(kind, ()))

    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        # the move from Cortex (keepfold.migrate), before anything reads or writes .keepfold/:
        # a set lookup after the first Vault of this root, two stats with nothing to move
        from keepfold import migrate

        if why := migrate.on_open(self.root):
            raise VaultError("vault_locked", why)
        self._tlock = threading.RLock()
        self._depth = 0
        self._jobs: set[tuple[str, int]] = set()  # (job lock, thread) held, see job_lock
        # path -> write number of its last write or removal, so a session close or a CLI
        # command commits only the files this process wrote (see wrote_since)
        self.written: dict[Path, int] = {}
        self.writes = 0

    def _track(self, path: Path) -> None:
        self.writes += 1
        self.written[Path(path)] = self.writes
        try:
            page = Path(path).relative_to(self.root).parts[:1] != (".keepfold",)
        except ValueError:  # not in this vault
            page = False
        if page:
            _CHANGES[self.root] = _CHANGES.get(self.root, 0) + 1
            _bump(self.root)
        for callback in on_track:  # the index store marks the file; vault.py imports no index
            try:
                callback(self.root, Path(path))
            except Exception as e:  # noqa: BLE001  (a cache must never fail a write)
                log.warning("write callback failed (%s)", type(e).__name__)

    def changes(self) -> int:
        """Writes and removals of files outside `.keepfold/` made through any Vault of this root
        in this process (the server's cue that its index must rescan now)."""
        return _CHANGES.get(self.root, 0)

    def wrote_since(self, mark: int) -> set[Path]:
        """Files written or removed through this Vault after `self.writes` was `mark`."""
        return {p for p, n in list(self.written.items()) if n > mark}

    # ---- paths ------------------------------------------------------------

    def path_for(self, kind: str, id: str) -> Path:
        if kind not in self.KIND_DIRS:
            raise VaultError(
                "invalid_argument",
                f"Unknown kind '{kind}'; use one of {', '.join(self.KIND_DIRS)}.",
            )
        if not isinstance(id, str) or not ID_RE.fullmatch(id):
            raise VaultError("invalid_id", "IDs must match ^[a-z0-9][a-z0-9.-]{0,80}$.")
        path = self._contained(self.root / self.KIND_DIRS[kind] / f"{id}.md")
        if not path.is_file():  # an extra folder's page; else the main folder's path
            return next(
                (
                    p
                    for d in self.EXTRA_DIRS.get(kind, ())
                    if (p := self._contained(self.root / d / f"{id}.md")).is_file()
                ),
                path,
            )
        return path

    def _contained(self, path: Path) -> Path:
        p = Path(path)
        p = (p if p.is_absolute() else self.root / p).resolve()
        if not p.is_relative_to(self.root):
            raise VaultError("invalid_id", "The path must stay inside the vault.")
        return p

    # ---- reading ----------------------------------------------------------

    def _parse(self, path: Path, kind: str, snap=None, entry: os.DirEntry | None = None) -> Note:
        seams.check(self.root, "read")  # before the cache: it may hold a page from before the mark
        hit = _PARSED.get(path)
        if entry is not None and (hit is None or len(hit[0]) == 2):
            # a walk (iter_notes): the stat from the directory listing, which Windows gives
            # free, for what needs no inode: the store's row, and a cache entry seeded from the
            # store (a 2-tuple key). A page cached with its inode takes the path.stat below.
            try:
                es = entry.stat()
            except OSError:
                es = None
            if es is not None:
                k2 = (es.st_mtime_ns, es.st_size)
                if hit is not None and hit[0] == k2:
                    _remember(path, hit)
                    return Note(path, kind, path.stem, copy.copy(hit[1]), hit[2])
                if hit is None and snap is not None and (note := snap(path, kind, k2)):
                    return note
        st = path.stat()  # before the read: a change after it misses the cache next time
        key = (st.st_ino, st.st_mtime_ns, st.st_size)  # an atomic replace gets a new file id
        hit = _PARSED.get(path)  # again: another thread may have changed it
        # key[1:]: dashboard._snapshot_parses seeds from the index snapshot, which has no inode
        if hit is None or hit[0] not in (key, key[1:]):
            # `snap` (iter_notes): a read-only walk's index snapshot; never cached, as its
            # values are JSON, not the round-trip form a write needs
            if snap is not None and (note := snap(path, kind, key[1:])) is not None:
                return note
            text = path.read_bytes().decode("utf-8")
            parts = _split(text)
            fields = CommentedMap() if parts is None else _load_fm(parts[1])
            hit = (key, fields, text if parts is None else parts[3])
        _remember(path, hit)
        # shortcut: a shallow copy guards top-level edits only; nested lists are shared, and
        # no caller mutates them. Deep-copy here if one ever must.
        return Note(path, kind, path.stem, copy.copy(hit[1]), hit[2])

    def read(self, kind: str, id: str) -> Note:
        path = self.path_for(kind, id)
        if not path.is_file() or not seams.allowed(self.root, "read"):
            raise VaultError("unknown_id", f"No {kind} note '{id}'; check the id with find.")
        try:
            return self._parse(path, kind)
        except Exception as e:  # YAML, fence or encoding errors
            raise VaultError(
                "invalid_argument", f"{path.name} cannot be parsed: {parse_error(e)}"
            ) from e

    def read_path(self, path: Path) -> Note:
        """Read a vault file outside the kind folders, such as BRIEF.md, Today.md or inbox.md."""
        p = self._contained(path)
        if not p.is_file() or not seams.allowed(self.root, "read"):
            raise VaultError("unknown_id", f"{p.name} does not exist in the vault.")
        kinds = {d: k for k, d in self.KIND_DIRS.items()}
        extra = {d: k for k, ds in self.EXTRA_DIRS.items() for d in ds}
        try:
            return self._parse(
                p,
                "file"
                if p.parent == self.root
                else extra.get(p.parent.relative_to(self.root).as_posix())
                or kinds.get(p.parent.name, "file"),
            )
        except Exception as e:
            raise VaultError(
                "invalid_argument", f"{p.name} cannot be parsed: {parse_error(e)}"
            ) from e

    def note_paths(self, kind: str) -> list[Path]:
        """The .md files of a kind folder (note_entries)."""
        return [Path(e.path) for e in self.note_entries(kind)]

    def note_entries(self, kind: str) -> Iterator[os.DirEntry]:
        """The directory entries of a kind folder's .md files: the one folder rule of
        note_paths and the index's scan. browse/ is read recursively (the site pages sit in
        browse/sites/<category>/) except its private/ subfolder, which is never entered."""
        if not seams.allowed(self.root, "read"):
            return
        deep, normcase = kind == "browse", os.path.normcase
        hidden = normcase(self.root / PRIVATE_BROWSE_DIR)
        todo = [
            str(self.root / d)
            for d in reversed((self.KIND_DIRS[kind],) if deep else self.dirs(kind))
        ]
        while todo:
            try:
                with os.scandir(todo.pop()) as it:
                    entries = list(it)
            except OSError:  # no such folder (yet), or not a folder
                continue
            sub = []
            for e in entries:
                # as glob: any case on Windows; a plain ".md" skips normcase (50k files a scan)
                if e.name.endswith(".md") or normcase(e.name).endswith(".md"):
                    yield e
                if deep and e.is_dir(follow_symlinks=False) and os.path.normcase(e.path) != hidden:
                    sub.append(e.path)
            todo += reversed(sub)

    def iter_notes(
        self, kind: str | None = None, snap=None, readonly: bool = False
    ) -> Iterator[Note]:
        """Every note of `kind` (None: all kinds). `snap`: index.snapshot_lookup's, for a
        read-only walk; its notes hold JSON values. `readonly` (for a caller that never writes
        a note back, see `read_notes`): `snap` is the search store's, read through a read-only
        connection, so a page whose stat still matches its row costs a lookup, not a YAML parse,
        and none of it enters `_PARSED`. No store (a first run, memory-only, none yet) or a
        stale row: the file is read as ever."""
        kinds = [kind] if kind else list(self.KIND_DIRS)
        sites = self.root / self.KIND_DIRS["browse"] / "sites"
        con = None
        if readonly and snap is None:
            if con := index_ro.connect(self.root):
                snap = _store_lookup(self.root, con)
        try:
            for k in kinds:
                if k not in self.KIND_DIRS:
                    raise VaultError("invalid_argument", f"Unknown kind '{k}'.")
                # sorted as the Paths would be (their parts, case folded on Windows), without
                # building a Path per comparison
                sep, fold = os.sep, os.path.normcase
                for e in sorted(self.note_entries(k), key=lambda e: fold(e.path).split(sep)):
                    path = Path(e.path)
                    # browse site pages (browse/sites/<category>/, up to tens of thousands) are
                    # for find and recall, which read note_paths; whole-vault walks skip them
                    # (R2-10)
                    if k == "browse" and path.parent.parent == sites:  # only browse/ has sites/
                        continue
                    if not ID_RE.fullmatch(path.stem):
                        log.warning("skipping %s: file name is not a valid id", path)
                        continue
                    try:
                        yield self._parse(path, k, snap, e)
                    except Exception as e:
                        log.warning("skipping %s: %s", path, parse_error(e))
        finally:
            if con is not None:
                con.close()

    # ---- lock ---------------------------------------------------------------

    @contextmanager
    def lock(self, timeout: float = 5.0):
        """Exclusive vault lock: .keepfold/lock (O_EXCL) holding "pid ts host". Reentrant per
        Vault."""
        if not self._tlock.acquire(timeout=timeout):
            raise VaultError(
                "vault_locked",
                "Keepfold is busy with another task here; wait a few seconds and try again.",
            )
        try:
            if self._depth == 0:
                self._acquire_file(timeout)
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
                if self._depth == 0:
                    self._release_file()
        finally:
            self._tlock.release()

    @contextmanager
    def job_lock(self, rel: str, timeout: float, busy: str):
        """A lock file `rel` for a long job (a browse import), apart from the vault lock so
        short writes go on meanwhile: the same "pid ts host" file and stale rules (a crashed
        holder never leaves it stuck), reentrant per Vault and thread. VaultError("busy",
        `busy`) when another holder keeps it past `timeout`."""
        key = (rel, threading.get_ident())
        if key in self._jobs:
            yield
            return
        path = self.root / rel
        try:
            token = self._take(path, timeout)
        except VaultError as e:
            if e.code != "vault_locked":  # the format gate's refusal keeps its own code
                raise
            raise VaultError("busy", busy) from None
        self._jobs.add(key)
        try:
            yield
        finally:
            self._jobs.discard(key)
            self._drop(path, token)

    @property
    def _lock_path(self) -> Path:
        return self.root / ".keepfold" / "lock"

    def _acquire_file(self, timeout: float) -> None:
        self._token = self._take(self._lock_path, timeout)

    def _take(self, path: Path, timeout: float) -> str:
        # D7 §2.1: every lock passes the format gate, but for the thread migrating this Vault
        # (vault_format.migrating): per Vault and thread, so the same Vault's other threads (an
        # MCP server's tool calls) still get vault_upgrading instead of waiting on the lock
        if getattr(self, "_migrating", None) != threading.get_ident():
            vault_format.check_writable(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout
        while True:
            # 3 counter digits after the ms keep tokens unique: before Python 3.13 time.time() on
            # Windows ticks every 15.6 ms, so two takes in one tick shared a token, the loser's
            # discard unmarked the holder's, and its live lock looked like a leftover to steal
            # the 4th field, born, is this process's start time (audit #2). An older Keepfold
            # splits it into the host, sees another PC and applies the 120 s age rule: the same
            # as a hostname change, accepted
            token = (
                f"{os.getpid()} {time.time():.3f}{next(_SEQ) % 1000:03d} "
                f"{socket.gethostname()} {_born(os.getpid()):.0f}"
            )
            _HELD.add(token)  # before the file shows it, so no reader takes it for a leftover
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError, PermissionError:
                _HELD.discard(token)
                if self._steal_if_stale(path):
                    continue
                if time.monotonic() >= deadline:
                    raise VaultError("vault_locked", _holder_text(path)) from None
                time.sleep(0.05)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(token)
            return token

    def _steal_if_stale(self, path: Path) -> bool:
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            age = time.time() - path.stat().st_mtime
        except OSError:
            return False  # vanished or being written; retry the create
        if content in _HELD:
            return False  # this process holds it now, even if gethostname() changed since
        # a holder this host can see is stale when its pid is dead, or when the process with
        # that pid started after the lock was written (G4: a pid reused after a reboot); its
        # start time unknown, a lock under 10 x LOCK_STALE_S stays (R2-3: a long sites.write).
        # No readable pid, or another host's: the file's age decides
        try:
            pid_s, ts_s, *rest = content.split()  # gethostname() never holds a space
            pid, ts = int(pid_s), float(ts_s)
            born = float(rest[1]) if len(rest) > 1 else 0  # 0: an older token or unknown
            age = time.time() - ts
            local = not rest or rest[0] == socket.gethostname()
        except ValueError:
            local = False
        if local and pid == os.getpid():
            pass  # this process's own leftover: not in _HELD (checked above), so stale
        elif local and _pid_alive(pid):
            started = _pid_started(pid)
            known = bool(born) and started is not None
            if known and abs(started - born) <= _BORN_TOL_S:
                return False  # the holder itself, whatever the clock did since the take
            if known and _FIXED_START:
                pass  # another start time on a fixed clock: a reused pid, so stale
            elif (
                started <= ts + 5
                if started is not None  # 5 s of clock slack
                else age <= 10 * LOCK_STALE_S
            ):
                return False
        elif not local and age <= LOCK_STALE_S:
            return False
        # shortcut: a second stealer could race between this read and unlink; the window is
        # tiny and only opens after a crash. Upgrade to rename-then-verify if it ever bites.
        try:
            if path.read_text(encoding="utf-8", errors="replace") == content:
                path.unlink()
                log.warning("stole a stale vault lock (%s)", content)
        except OSError:
            pass
        return True

    def _release_file(self) -> None:
        self._drop(self._lock_path, self._token)

    @staticmethod
    def _drop(path: Path, token: str) -> None:
        _HELD.discard(token)  # a file left behind is now a leftover this process may steal
        for attempt in range(REPLACE_TRIES):
            try:
                if path.read_text(encoding="utf-8", errors="replace") == token:
                    path.unlink()
                return
            except FileNotFoundError:
                return
            except OSError:  # Windows: another process is reading the file; it lets go soon
                time.sleep(0.01 * (attempt + 1))

    # ---- writing --------------------------------------------------------------

    def _atomic_write(
        self, path: Path, text: str | bytes, expect: os.stat_result | None = None
    ) -> bool:
        """Temp file + os.replace with retry. Returns False if the file changed since `expect`."""
        seams.check(self.root, "write")

        def unchanged() -> bool:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size) == (expect.st_mtime_ns, expect.st_size)

        try:
            if not atomic.replace(path, text, guard=None if expect is None else unchanged):
                return False
        except PermissionError:
            raise VaultError("vault_locked", atomic.locked_text(path)) from None
        except OSError as e:
            if full := disk_full(e):
                raise full from e
            raise
        self._track(path)
        return True

    def _mutate(self, path: Path, change: Callable[[str], str], cap: bool = True) -> bool:
        """Lock, read, apply `change`, write; reread and reapply if the file changed meanwhile."""
        seams.check(self.root, "write")  # before the read: `change`'s errors may quote the page
        with self.lock():
            for _ in range(5):
                try:
                    st = path.stat()
                    text = path.read_bytes().decode("utf-8")
                except FileNotFoundError:
                    raise VaultError(
                        "unknown_id", f"{path.name} does not exist; check the id with find."
                    ) from None
                new = change(text)
                if new == text:
                    return False
                if cap and path.suffix == ".md":
                    check_page_size(new, text)
                if self._atomic_write(path, new, expect=st):
                    return True
                log.info("%s changed during the edit; rereading", path)
            raise VaultError("vault_locked", f"{path.name} keeps changing; try again.")

    def _edit_fields(self, kind: str, id: str, values: dict) -> None:
        def change(text: str) -> str:
            parts = _split(text)
            if parts is None:
                raise VaultError("invalid_argument", f"{id} has no frontmatter.")
            head, fm, close, body = parts
            data = _load_fm(fm)
            for k, v in values.items():
                if v is None:
                    data.pop(k, None)
                else:
                    data[k] = _to_yaml(v)
            return head + _dump_fm(data, _newline(text)) + close + body

        self._mutate(self.path_for(kind, id), change)

    def set_field(self, kind: str, id: str, field: str, value) -> None:
        if field in TOOL_PROPS or field == "merged_into":
            raise VaultError(
                "invalid_argument", f"'{field}' is computed by Keepfold and cannot be set by hand."
            )
        if field not in SET_FIELD_WHITELIST.get(kind, set()):
            allowed = sorted(SET_FIELD_WHITELIST.get(kind, set()))
            raise VaultError(
                "invalid_argument",
                f"'{field}' cannot be set on a {kind}; settable fields: {', '.join(allowed)}.",
            )
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise VaultError("invalid_argument", "The value must be a string or a number.")
        allowed_values = ENUMS.get((kind, field))
        if allowed_values and value not in allowed_values:
            raise VaultError(
                "invalid_argument", f"{field} must be one of {', '.join(sorted(allowed_values))}."
            )
        if (kind, field) in (("assessment", "date"), ("track", "deadline")):
            check_day(field, value)
        scan_secrets(str(value))
        self._edit_fields(kind, id, {field: value})

    def set_tool_props(self, kind: str, id: str, status: str, next_date: str | None) -> None:
        """Write keepfold_status and keepfold_next; a None next_date removes keepfold_next."""
        self._edit_fields(kind, id, {"keepfold_status": status, "keepfold_next": next_date})

    def append_to_section(
        self, kind: str, id: str, heading: str, text: str, cap: bool = True
    ) -> None:
        scan_secrets(text)

        def change(full: str) -> str:
            parts = _split(full)
            prefix = "".join(parts[:3]) if parts else ""
            body = parts[3] if parts else full
            nl = _newline(full)
            lines = body.splitlines(keepends=True)
            start, end = _section(lines, heading)
            at = start
            for j in range(end - 1, start - 1, -1):
                if lines[j].strip():
                    at = j + 1
                    break
            if at > 0 and not lines[at - 1].endswith("\n"):
                lines[at - 1] += nl
            new = text.replace("\r\n", "\n").rstrip("\n").replace("\n", nl) + nl
            if at < len(lines) and HEADING_RE.match(lines[at].rstrip("\r\n")):
                new += nl  # keep a blank line before the next heading
            lines.insert(at, new)
            return prefix + "".join(lines)

        self._mutate(self.path_for(kind, id), change, cap)

    def check_item(self, kind: str, id: str, section: str, item_text: str, ask: str = "") -> bool:
        """Tick the one unchecked item in `section` containing `item_text`; `ask` (an AI app's
        tick, DONEW: " (ask)") is appended to the item, for the user to remove when they agree.

        Returns False if it was already ticked; raises invalid_argument if none or several match.
        """
        changed = False

        def change(full: str) -> str:
            nonlocal changed
            parts = _split(full)
            prefix = "".join(parts[:3]) if parts else ""
            lines = (parts[3] if parts else full).splitlines(keepends=True)
            start, end = _section(lines, section)
            hits = [
                i
                for i in range(start, end)
                if UNCHECKED_RE.match(lines[i]) and item_text in lines[i]
            ]
            if len(hits) > 1:
                raise VaultError(
                    "invalid_argument",
                    f"{len(hits)} items in '{section}' match; give more of the item text.",
                )
            if not hits:
                if any(
                    CHECKED_RE.match(lines[i]) and item_text in lines[i] for i in range(start, end)
                ):
                    changed = False
                    return full
                raise VaultError(
                    "invalid_argument",
                    f"No unchecked item in '{section}' matches; check the item text.",
                )
            line = lines[hits[0]].replace("[ ]", "[x]", 1)
            body = line.rstrip("\r\n")
            lines[hits[0]] = body + ask + line[len(body) :]
            changed = True
            return prefix + "".join(lines)

        self._mutate(self.path_for(kind, id), change)
        return changed

    def create_note(
        self,
        kind: str,
        id: str,
        fields: dict,
        body: str,
        folder: str | None = None,
        cap: bool = True,
    ) -> Path:
        """A new page in its kind's folder, or in `folder`, one of Vault.dirs(kind). A page
        over MAX_PAGE_BYTES is refused unless `cap` is False (importers of the owner's data)."""
        seams.check(self.root, "write")  # before the clash checks, which name existing pages
        path = self.path_for(kind, id)
        if folder is not None:
            if folder not in self.dirs(kind):
                raise VaultError("invalid_argument", f"A {kind} page cannot go in {folder}/.")
            if not path.exists():
                path = self._contained(self.root / folder / f"{id}.md")
        if fields.get("id", id) != id:
            raise VaultError("invalid_argument", "fields.id must match the note id.")
        data = CommentedMap((k, _to_yaml(v)) for k, v in {"id": id, **fields}.items())
        if body and not body.endswith("\n"):
            body += "\n"
        text = "---\n" + _dump_fm(data, "\n") + "---\n" + body
        if cap:
            check_page_size(text)
        scan_secrets(text)
        with self.lock():
            if path.exists():
                raise VaultError(
                    "invalid_argument", f"{kind} '{id}' already exists; patch it instead."
                )
            # ids are unique across kinds: the index keys nodes by id alone
            # and across the stamp's declared folders, a newer Keepfold's kinds too (D7 §1.6)
            other = next(
                (
                    k
                    for k in self.KIND_DIRS
                    for d in self.dirs(k)
                    if (self.root / d / f"{id}.md").is_file()
                ),
                None,
            ) or next(
                (
                    "page"
                    for d in vault_format.declared_dirs(self.root)
                    if (self.root / d / f"{id}.md").is_file()
                ),
                None,
            )
            if other:
                title = fields.get("title") or id
                raise VaultError(
                    "invalid_id",
                    f"The id '{id}' is already the {other} "
                    f"'{id}', and ids are unique across kinds (force does not "
                    f"override this); use that note or choose another title, "
                    f"such as '{title} {kind}' (id {id}-{kind}).",
                    [id],
                )
            path.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(path, text)
        return path

    def append_journal(self, day: str, hhmm: str, text: str) -> None:
        """Add `- HH:MM text` under ## Log of the journal page for `day`, creating it if missing."""
        text = " ".join(text.split())
        scan_secrets(text)
        from keepfold.relink import journal_up  # lazy: relink imports this module

        with self.lock():
            if not self.path_for("journal", day).is_file():
                up = journal_up(self, day)  # Obsidian's graph: day -> month -> topic map
                self.create_note(
                    "journal",
                    day,
                    {"title": f"Journal {day}", "kind": "journal", "date": day},
                    (f"Up: [[{up}]]\n\n" if up else "") + "## Log\n",
                )
            self.append_to_section("journal", day, "Log", f"- {hhmm} {text}")

    def append_log(self, day: str, type: str, title: str) -> None:
        """Add `## [day] type | title` to log.md; earlier lines are never touched."""
        line = f"## [{day}] {type} | {' '.join(str(title).split())}\n"
        path = self.root / "log.md"
        with self.lock():
            old = path.read_bytes().decode("utf-8") if path.is_file() else "# Log\n\n"
            self.write_text(path, old + line)

    def remove(self, path: Path) -> bool:
        """Delete one vault file under the lock, retrying a Windows sharing error. False if it
        was not there."""
        seams.check(self.root, "write")
        return self._remove(path)

    def _remove(self, path: Path) -> bool:
        """`remove` without the business gate: for seams.release alone."""
        p = self._contained(path)
        with self.lock():
            _PARSED.pop(p, None)
            for attempt in range(REPLACE_TRIES):
                try:
                    p.unlink()
                    self._track(p)
                    return True
                except FileNotFoundError:
                    return False
                except PermissionError:
                    if attempt == REPLACE_TRIES - 1:
                        raise VaultError("vault_locked", atomic.locked_text(path)) from None
                    time.sleep(0.05 * 2**attempt)
        return False  # unreachable

    def sweep_tmp(self, older_than: float = 3600) -> int:
        """Delete the `.<name>.*.tmp` files (atomic.replace's temp names) a crash left, older
        than `older_than` seconds, in the vault folder, `.keepfold/` and the kind folders (one
        scandir each, not a walk of the vault), under the vault lock. A vault that refuses
        writes, or a busy lock, leaves them. Returns how many were deleted."""
        if not seams.allowed(self.root, "write") or vault_format.state(self.root).status not in (
            "current",
            "needs_upgrade",
        ):
            return 0
        folders = [
            self.root,
            self.root / ".keepfold",
            *(self.root / d for k in self.KIND_DIRS for d in self.dirs(k)),
        ]
        cut, gone = time.time() - older_than, 0
        try:
            with self.lock(timeout=1.0):
                for folder in folders:
                    try:
                        with os.scandir(folder) as it:
                            found = [
                                e for e in it if e.name.startswith(".") and e.name.endswith(".tmp")
                            ]
                    except OSError:  # no such folder (yet)
                        continue
                    for e in found:
                        try:
                            if e.is_file(follow_symlinks=False) and e.stat().st_mtime < cut:
                                os.unlink(e.path)
                                gone += 1
                        except OSError:  # taken or removed meanwhile
                            continue
        except VaultError:  # busy, or the format gate
            pass
        return gone

    def move(self, src: Path, dst: Path) -> None:
        """Move one vault file under the lock: `dst` written atomically with `src`'s bytes and
        mtime, then `src` removed. A crash between leaves the same bytes in both, and a rerun
        finishes; VaultError when `dst` already holds something else."""
        seams.check(self.root, "write")
        src, dst = self._contained(src), self._contained(dst)
        with self.lock():
            st, data = src.stat(), src.read_bytes()
            if dst.exists() and dst.read_bytes() != data:
                raise VaultError(
                    "invalid_argument",
                    f"{dst.name} is already in {dst.parent.relative_to(self.root).as_posix()}/.",
                )
            dst.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(dst, data)
            os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))  # pages keep their dates
            self.remove(src)

    def update_text(
        self, path: Path, change: Callable[[str], str], default: str = "", cap: bool = True
    ) -> bool:
        """Read-modify-write a page the owner may edit at the same time (B13): `change` (which
        may run more than once) gets the text, or `default` if the file is missing, and an
        outside edit made meanwhile is reread instead of overwritten. False: nothing changed."""
        p = self._contained(path)

        def scanned(text: str) -> str:
            new = change(text)
            if new != text:
                scan_secrets(new)
            return new

        with self.lock():
            if p.is_file():
                return self._mutate(p, scanned, cap)
            new = scanned(default)
            if new == default:
                return False
            if cap and p.suffix == ".md":
                check_page_size(new)
            p.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(p, new)
            return True

    def write_text(self, path: Path, text: str) -> Path:
        """Atomic write for generated files (Today.md, session notes, dashboard). Files under
        `.keepfold/` are git-ignored local caches and views, never committed, so they skip the
        secret scan (scanning an 18.8 MB dashboard took ~10 s at 5k pages)."""
        p = self._contained(path)
        if not p.is_relative_to(self.root / ".keepfold"):
            scan_secrets(text)
        with self.lock():
            p.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(p, text)
        return p
