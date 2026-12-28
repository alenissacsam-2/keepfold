"""Writing pages: the write side of `Vault`; every write takes the lock and uses `atomic`."""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, cast

from ruamel.yaml.comments import CommentedMap

from keepfold import atomic, cachedir, seams, vault_format
from keepfold.atomic import REPLACE_TRIES

from . import frontmatter, reading
from .errors import VaultError, check_page_size, disk_full, invalid
from .host import WriteHost
from .schema import (
    CHECKED_RE,
    ENUMS,
    HEADING_RE,
    SET_FIELD_WHITELIST,
    TOOL_PROPS,
    UNCHECKED_RE,
    check_day,
    check_minute,
)
from .secret_scan import scan_secrets

if TYPE_CHECKING:
    from .handle import Vault

log = logging.getLogger(__package__)

__all__ = [
    "WriteMixin",
]


def _new_page_text(id: str, fields: dict, body: str) -> str:
    """The file text of a new page: its front matter (`id` first) and its body."""
    data = CommentedMap((k, frontmatter._to_yaml(v)) for k, v in {"id": id, **fields}.items())
    if body and not body.endswith("\n"):
        body += "\n"
    return "---\n" + frontmatter._dump_fm(data, "\n") + "---\n" + body


# atomic.replace's temp name, `.<file name>.<8 random characters>.tmp` (tempfile.mkstemp): a
# user's own hidden `.x.tmp` is not matched
_TMP_NAME = re.compile(r"\..+\.[a-z0-9_]{8}\.tmp")


def _stale_tmp(folder: Path, cut: float) -> list[str]:
    """Paths of the temp files of `folder` last changed before `cut` (a time)."""
    try:
        with os.scandir(folder) as it:
            found = [e for e in it if _TMP_NAME.fullmatch(e.name)]
    except OSError:  # no such folder (yet)
        return []
    old = []
    for e in found:
        try:
            if e.is_file(follow_symlinks=False) and e.stat().st_mtime < cut:
                old.append(e.path)
        except OSError:  # removed meanwhile
            continue
    return old


def _sweep_folder(folder: Path, cut: float) -> int:
    """Delete the temp files of `folder` last changed before `cut` (a time); how many went."""
    gone = 0
    for path in _stale_tmp(folder, cut):
        try:
            os.unlink(path)
            gone += 1
        except OSError:  # taken or removed meanwhile
            continue
    return gone


class WriteMixin(WriteHost):
    """Writing pages: atomic replace, field and section edits, new pages, moves and removals."""

    def _atomic_write(
        self, path: Path, text: str | bytes, expect: os.stat_result | None = None
    ) -> bool:
        """Temp file + os.replace with retry. Returns False if the file changed since `expect`."""
        seams.check(self.root, "write")

        def unchanged() -> bool:
            if expect is None:  # never called then: `guard` is None below
                return True
            st = path.stat()
            return (st.st_mtime_ns, st.st_size) == (expect.st_mtime_ns, expect.st_size)

        self._journal(path)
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

    def _mutate(
        self, path: Path, change: Callable[[str], str], cap: bool = True, *, pending=None
    ) -> bool:
        """Lock, read, apply `change`, write; reread and reapply if the file changed meanwhile.
        `pending` (a `Pending`): the claim write's event is sent just before the page is."""
        seams.check(self.root, "write")  # before the read: `change`'s errors may quote the page
        with self.lock():
            try:
                return self._rewrite(path, change, cap, pending)
            except Exception:
                self._claim_abort(pending)  # the line did not land: its event is voided now
                raise

    def _rewrite(self, path: Path, change: Callable[[str], str], cap: bool, pending) -> bool:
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
            self._claim_first(path, pending)
            if self._atomic_write(path, new, expect=st):
                self._claim_landed(pending)
                return True
            log.info("%s changed during the edit; rereading", path)
        raise VaultError("vault_locked", f"{path.name} keeps changing; try again.")

    def _edit_fields(self, kind: str, id: str, values: dict) -> None:
        def change(text: str) -> str:
            parts = frontmatter._split(text)
            if parts is None:
                raise invalid(f"{id} has no frontmatter.")
            head, fm, close, body = parts
            data = frontmatter._load_fm(fm)
            for k, v in values.items():
                if v is None:
                    data.pop(k, None)
                else:
                    data[k] = frontmatter._to_yaml(v)
            return head + frontmatter._dump_fm(data, frontmatter._newline(text)) + close + body

        self._mutate(self.path_for(kind, id), change)

    def set_field(self, kind: str, id: str, field: str, value) -> None:
        """Set one whitelisted front matter field of a page to a string or number, checked against
        the kind's enum and secret scan. VaultError for a field a tool may not set."""
        if field in TOOL_PROPS or field == "merged_into":
            raise invalid(f"'{field}' is computed by Keepfold and cannot be set by hand.")
        if field not in SET_FIELD_WHITELIST.get(kind, set()):
            allowed = sorted(SET_FIELD_WHITELIST.get(kind, set()))
            raise invalid(
                f"'{field}' cannot be set on a {kind}; settable fields: {', '.join(allowed)}.",
            )
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise invalid("The value must be a string or a number.")
        allowed_values = ENUMS.get((kind, field))
        if allowed_values and value not in allowed_values:
            raise invalid(f"{field} must be one of {', '.join(sorted(allowed_values))}.")
        if (kind, field) in (("assessment", "date"), ("track", "deadline")):
            check_day(field, value)
        if (kind, field) == ("loop", "remind_at"):
            check_minute(field, value)
        scan_secrets(str(value))
        self._edit_fields(kind, id, {field: value})

    def set_space(self, kind: str, id: str, space: str) -> None:
        """Put a page in `space` (keepfold.spaces). The server stamps it on the pages an app
        limited to some spaces creates; `set_field` refuses `space`, so no tool input sets it."""
        self._edit_fields(kind, id, {"space": space})

    def set_tool_props(self, kind: str, id: str, status: str, next_date: str | None) -> None:
        """Write keepfold_status and keepfold_next; a None next_date removes keepfold_next."""
        self._edit_fields(kind, id, {"keepfold_status": status, "keepfold_next": next_date})

    def append_to_section(
        self, kind: str, id: str, heading: str, text: str, cap: bool = True, *, pending=None
    ) -> None:
        """Add `text` at the end of the section under `heading`, keeping a blank line before the
        next heading. `cap` False: no page size limit (importers of the owner's data). `pending`:
        see `_mutate`."""
        scan_secrets(text)

        def change(full: str) -> str:
            parts = frontmatter._split(full)
            prefix = "".join(parts[:3]) if parts else ""
            body = parts[3] if parts else full
            nl = frontmatter._newline(full)
            lines = body.splitlines(keepends=True)
            start, end = frontmatter._section(lines, heading)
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

        self._mutate(self.path_for(kind, id), change, cap, pending=pending)

    def check_item(self, kind: str, id: str, section: str, item_text: str, ask: str = "") -> bool:
        """Tick the one unchecked item in `section` containing `item_text`; `ask` (an AI app's
        tick, DONEW: " (ask)") is appended to the item, for the user to remove when they agree.

        Returns False if it was already ticked; raises invalid_argument if none or several match.
        """
        changed = False

        def change(full: str) -> str:
            nonlocal changed
            parts = frontmatter._split(full)
            prefix = "".join(parts[:3]) if parts else ""
            lines = (parts[3] if parts else full).splitlines(keepends=True)
            start, end = frontmatter._section(lines, section)
            hits = [
                i
                for i in range(start, end)
                if UNCHECKED_RE.match(lines[i]) and item_text in lines[i]
            ]
            if len(hits) > 1:
                raise invalid(
                    f"{len(hits)} items in '{section}' match; give more of the item text.",
                )
            if not hits:
                if any(
                    CHECKED_RE.match(lines[i]) and item_text in lines[i] for i in range(start, end)
                ):
                    changed = False
                    return full
                raise invalid(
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
        *,
        cap: bool = True,
    ) -> Path:
        """A new page in its kind's folder, or in `folder`, one of Vault.dirs(kind). A page
        over MAX_PAGE_BYTES is refused unless `cap` is False (importers of the owner's data)."""
        seams.check(self.root, "write")  # before the clash checks, which name existing pages
        path = self._new_page_path(kind, id, folder)
        if fields.get("id", id) != id:
            raise invalid("fields.id must match the note id.")
        text = _new_page_text(id, fields, body)
        if cap:
            check_page_size(text)
        scan_secrets(text)
        with self.lock():
            if path.exists():
                raise invalid(f"{kind} '{id}' already exists; patch it instead.")
            self._refuse_taken_id(kind, id, fields)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(path, text)
        return path

    def _new_page_path(self, kind: str, id: str, folder: str | None) -> Path:
        """Where a new page goes: its kind's folder, or `folder` when it names one of the kind's."""
        path = self.path_for(kind, id)
        if folder is not None:
            if folder not in self.dirs(kind):
                raise invalid(f"A {kind} page cannot go in {folder}/.")
            if not path.exists():
                path = self._contained(self.root / folder / f"{id}.md")
        return path

    def _refuse_taken_id(self, kind: str, id: str, fields: dict) -> None:
        """Ids are unique across kinds (the index keys nodes by id alone), and across the folders
        the format stamp declares, so a newer Keepfold's kinds count too."""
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

    def append_journal(self, day: str, hhmm: str, text: str) -> None:
        """Add `- HH:MM text` under ## Log of the journal page for `day`, creating it if missing."""
        text = " ".join(text.split())
        scan_secrets(text)
        from keepfold.relink import journal_up  # lazy: relink imports this module

        with self.lock():
            if not self.path_for("journal", day).is_file():
                up = journal_up(
                    cast("Vault", self), day
                )  # only Vault mixes this class in  # Obsidian's graph: day -> month -> topic map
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
        raw = Path(path) if Path(path).is_absolute() else self.root / path
        # a link is removed itself, never the file it points to (which may be outside the vault)
        p = self._contained(raw.parent) / raw.name if raw.is_symlink() else self._contained(path)
        with self.lock():
            reading._PARSED.pop(p, None)
            self._journal(p)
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
        cut, gone = time.time() - older_than, 0
        try:
            with self.lock(timeout=1.0):
                for folder in self._tmp_folders():
                    gone += _sweep_folder(folder, cut)
        except VaultError:  # busy, or the format gate
            pass
        return gone

    def _tmp_folders(self) -> list[Path]:
        return [
            self.root,
            self.root / ".keepfold",
            cachedir.where(self.root)[1],  # where the caches live now: a crash left a temp file
            *([own] if (own := self.state_folder()) else []),  # and this device's state
            *(self.root / d for k in self.KIND_DIRS for d in self.dirs(k)),
        ]

    def tmp_left(self, older_than: float = 3600) -> int:
        """How many temp files `sweep_tmp` would delete (a read: no lock, nothing removed)."""
        cut = time.time() - older_than
        return sum(len(_stale_tmp(f, cut)) for f in self._tmp_folders())

    def move(self, src: Path, dst: Path) -> None:
        """Move one vault file under the lock: `dst` written atomically with `src`'s bytes and
        mtime, then `src` removed. A crash between leaves the same bytes in both, and a rerun
        finishes; VaultError when `dst` already holds something else."""
        seams.check(self.root, "write")
        src, dst = self._contained(src), self._contained(dst)
        with self.lock():
            st, data = src.stat(), src.read_bytes()
            if dst.exists() and dst.read_bytes() != data:
                raise invalid(
                    f"{dst.name} is already in {dst.parent.relative_to(self.root).as_posix()}/.",
                )
            dst.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(dst, data)
            os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))  # pages keep their dates
            self.remove(src)

    def update_text(
        self,
        path: Path,
        change: Callable[[str], str],
        default: str = "",
        cap: bool = True,
        scan: bool = True,
    ) -> bool:
        """Read-modify-write a page the owner may edit at the same time: `change` (which
        may run more than once) gets the text, or `default` if the file is missing, and an
        outside edit made meanwhile is reread instead of overwritten. False: nothing changed.
        `scan` False: the secret scan is skipped, for a change that only removes text (a forget:
        a page that already held a key-like string must still be redacted)."""
        p = self._contained(path)

        def scanned(text: str) -> str:
            new = change(text)
            if scan and new != text:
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
        own = self.state_folder()
        if not (
            p.is_relative_to(self.root / ".keepfold")
            or p.is_relative_to(self.cache_folder())
            or (own and p.is_relative_to(own))
        ):
            scan_secrets(text)
        with self.lock():
            p.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(p, text)
        return p
