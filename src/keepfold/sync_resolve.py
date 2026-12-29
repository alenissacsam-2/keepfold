"""Two-device merge: resolve the conflict copies a sync tool (Syncthing, OneDrive, Dropbox)
leaves beside a page two devices edited (`sync_copies` finds them, `plan` says what to do with
each, `resolve` does it).

A copy of a page is one of:
- `same`: the copy equals the original once `keepfold_status` and `keepfold_next` (derived from
  events, restamped after) are left out; the copy goes.
- `merge`: a clean three-way merge exists; the merged text goes to the original, the copy goes.
  The base is the original's last committed text (`git show HEAD:<page>`) and the merge is
  `git merge-file` on temp files in `.keepfold/tmp/`. With no base (git off in the settings, git
  missing, the page never committed) nothing can merge: only `same` applies.
  Automatic merges cover ADDED lines only: HEAD is this device's last save, not always the
  two devices' common ancestor, so a side that lacks or changes a base line may be older, not
  newer (git would read it as a deletion and drop this device's text without a word). Each
  side's diff against the base must hold only inserted lines (`_insert_only`), and the merged
  text must keep every line of both sides (`_keeps`); else the copy is a `conflict`.
- `conflict`: a changed or removed line on either side, both sides changing the same lines, or
  front matter the merge would not read. Both files stay as they are, left for the user; a note
  never holds conflict markers.
- `skip`: not handled, with the reason: event files (events.py reads their copies itself),
  anything outside the kind folders and me/, browse pages, text that is not UTF-8, a copy
  whose original is gone, and a copy that holds text the user forgot.

Forgotten text never comes back. `forget` sweeps Keepfold's own pages and the stores, never the
copies of a page another device edited (it removes a page by its own path only), so a copy may
still hold what was forgotten here. A copy that is not `same` is checked against the ledger
(`_forgotten`: the page's path and id, forgotten phrases, claim lines) and left alone, unread
by anything that prints text. A device that lacks a key the ledger names cannot tell, so it
merges nothing either.

Every run that finds a copy adds one row of counts to `.keepfold/sync-conflicts.csv` (a plain
append-only history; no page name, so a forget leaves nothing in it). Every write and removal goes
through keepfold.vault. Private pages' copies are never read or
named (`sync_copies.find_visible`); `resolve` counts them as `private`.
"""

from __future__ import annotations

import contextlib
import difflib
import io
import logging
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from keepfold import session, sync_copies, tombstone
from keepfold.events import local_day
from keepfold.vault import Vault, VaultError, _load_fm, _split, logical

log = logging.getLogger(__name__)

PROPS = re.compile(r"keepfold_(?:status|next)[ \t]*:")
TOP_KEY = re.compile(r"([A-Za-z_][\w-]*)[ \t]*:")
MERGE_TIMEOUT_S = 30
CONFLICT_HINT = "open both, keep what you want in the original, delete the copy"
COMMIT_MESSAGE = "keepfold: sync resolve"
HISTORY = ".keepfold/sync-conflicts.csv"  # one row per run: counts only, never a page name
HISTORY_HEAD = "day,found,same,merge,conflict,skip,private\n"
APPLIED = ("same", "merge")  # the actions `resolve` carries out


def _strip(text: str) -> str:
    """`text` without its front matter's keepfold_status and keepfold_next lines."""
    try:
        parts = _split(text)
    except ValueError:
        return text
    if parts is None:
        return text
    head, fm, close, body = parts
    keep = [ln for ln in fm.splitlines(keepends=True) if not PROPS.match(ln)]
    return head + "".join(keep) + close + body


def _props(text: str) -> str:
    """The original's keepfold_status and keepfold_next lines, as they stand."""
    try:
        parts = _split(text)
    except ValueError:
        return ""
    return (
        ""
        if parts is None
        else "".join(ln for ln in parts[1].splitlines(keepends=True) if PROPS.match(ln))
    )


def _with_props(text: str, props: str) -> str:
    """`text` with `props` back at the end of its front matter (the restamp then fixes values)."""
    if not props:
        return text
    try:
        parts = _split(text)
    except ValueError:
        return text
    if parts is None:
        return text
    head, fm, close, body = parts
    return head + fm + ("" if fm.endswith("\n") or not fm else "\n") + props + close + body


def _fm_ok(text: str) -> bool:
    """Would the front matter still read (no duplicate key from two devices adding one)?"""
    try:
        parts = _split(text)
        if parts is None:
            return True
        keys = [m[1] for ln in parts[1].splitlines() if (m := TOP_KEY.match(ln))]
        _load_fm(parts[1])
    except Exception:  # noqa: BLE001  (YAML errors are not ValueErrors)
        return False
    return len(keys) == len(set(keys))


def _decode(raw: bytes) -> str | None:
    """UTF-8 text, or None for binary (a NUL) or a broken encoding."""
    if b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _base(vault: Vault, rel: str) -> tuple[str | None, str]:
    """(the page's text at HEAD, "") or (None, why there is none). Bytes, so a CRLF page stays
    as committed; the rev holds `./<path>` after a letter, never an option."""
    if not session.git_choice()[0]:
        return None, "git history is off in your settings, so there is nothing to merge against"
    exe = session.git_exe()
    if exe is None:
        return None, "git is not installed, so there is nothing to merge against"
    try:
        r = subprocess.run(
            [exe, *session.no_hooks(), "-C", str(vault.root), "show", f"HEAD:./{rel}"],
            capture_output=True,
            timeout=session.GIT_TIMEOUT_S,
            creationflags=session.NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
    except OSError, subprocess.TimeoutExpired:
        return None, "git did not answer, so there is nothing to merge against"
    text = _decode(r.stdout) if r.returncode == 0 else None
    if text is None:
        return None, "the page has no committed version to merge against"
    return text, ""


def _merge(vault: Vault, ours: str, base: str, theirs: str) -> str | None:
    """The clean three-way merge of `ours` and `theirs` over `base`, or None when the sides
    changed the same lines (or git failed). `git merge-file -p`: nothing is written but a
    private temp folder, `.keepfold/tmp/` (git-ignored, never synced as a page), removed after."""
    exe = session.git_exe()
    tmp_root = vault.root / ".keepfold" / "tmp"
    tmp_root.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix="merge-", dir=tmp_root))
    try:
        files = []
        for name, text in (("ours", ours), ("base", base), ("theirs", theirs)):
            (d / name).write_bytes(text.encode("utf-8"))
            files.append(str((d / name).resolve()))  # absolute: never read as an option
        r = subprocess.run(
            [exe, *session.no_hooks(), "merge-file", "-p", "--quiet", "--", *files],
            capture_output=True,
            timeout=MERGE_TIMEOUT_S,
            creationflags=session.NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        return _decode(r.stdout) if r.returncode == 0 else None
    except OSError, subprocess.TimeoutExpired:
        return None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _insert_only(base: str, side: str) -> bool:
    """Does `side` differ from `base` by inserted lines alone (no base line removed or changed)?"""
    ops = difflib.SequenceMatcher(
        None, base.splitlines(keepends=True), side.splitlines(keepends=True), autojunk=False
    ).get_opcodes()
    return all(op in ("equal", "insert") for op, *_ in ops)


def _keeps(merged: str, *sides: str) -> bool:
    """Does `merged` hold every line of each side, counted as a multiset?"""
    got = Counter(merged.splitlines(keepends=True))
    return all(not Counter(t.splitlines(keepends=True)) - got for t in sides)


def _forgotten(tomb: tombstone.Tombstone, rel: str, text: str) -> bool:
    """Does the copy `text` of page `rel` hold what was forgotten: the page itself (its path or
    id), a forgotten phrase, or a forgotten claim line of a me/ page?"""
    rel = logical(rel)  # a page's `me/` folder is `1-me/` in the rooms layout
    stem = Path(rel).stem
    if tomb.page(rel) or tomb.redact(stem) != stem or tomb.redact(text, lines=True) != text:
        return True
    if rel.startswith("me/"):
        from keepfold import claims

        return any(tomb.claim(r["page"], r["id"]) for r in claims.parse(stem, text))
    return False


# the page rules `keepfold.sync.pages` shares: which lines are derived, and what was forgotten
strip_props, props_of, with_props, forgotten = _strip, _props, _with_props, _forgotten


def _folders() -> tuple[str, ...]:
    """Where pages live, as prefixes: the kind folders (me/ among them) and the chat archive;
    browse pages are Keepfold's day pages, left out."""
    return tuple(d + "/" for k in Vault.KIND_DIRS if k != "browse" for d in Vault.dirs(k))


class _Verdict(NamedTuple):
    """What to do with one conflict copy; `merged` and `planned` are set only for `merge`."""

    action: str
    why: str
    merged: str | None = None
    planned: str | None = None


class _Decided(Exception):
    """A copy whose verdict is clear before any merge is tried (same, skip or conflict). It
    lets the checks of `_judge` stop at the first one that applies."""

    def __init__(self, action: str, why: str):
        super().__init__(why)
        self.verdict = _Verdict(action, why)


def _read_text(vault: Vault, rel: str, what: str, *, missing_ok: bool = False) -> str | None:
    """The UTF-8 text of `rel`. None when the file is gone and `missing_ok`; a skip when it
    cannot be read or is not UTF-8 (`what` names it: "copy" or "original")."""
    try:
        raw = (vault.root / rel).read_bytes()
    except OSError as e:
        if missing_ok and isinstance(e, FileNotFoundError):
            return None
        raise _Decided("skip", f"the {what} cannot be read") from None
    text = _decode(raw)
    if text is None:
        raise _Decided("skip", f"the {what} is not UTF-8 text")
    return text


def _refuse_forgotten(tomb: tombstone.Tombstone, orig: str, copy_text: str) -> None:
    """Skip a copy that may hold text the user forgot (see the module note)."""
    if tomb.missing:
        raise _Decided(
            "skip",
            "this device lacks a key for something you forgot, so it cannot tell "
            "whether the copy holds it",
        )
    if _forgotten(tomb, orig, copy_text):
        raise _Decided("skip", "holds text you forgot")


def _conflict(reason: str) -> _Verdict:
    return _Verdict("conflict", f"{reason}; {CONFLICT_HINT}")


def _merge_verdict(vault: Vault, orig: str, o_text: str, c_text: str) -> _Verdict:
    """`merge` when the lines each device added combine cleanly, else a `conflict` saying why."""
    base, why = _base(vault, orig)
    if base is None:
        return _conflict(why)
    ours, theirs, root = _strip(o_text), _strip(c_text), _strip(base)
    if not (_insert_only(root, ours) and _insert_only(root, theirs)):
        return _conflict(
            "one side lacks or changes lines this device saved, so Keepfold "
            "cannot tell which is newer"
        )
    merged = _merge(vault, ours, root, theirs)
    if merged is None:
        return _conflict("both devices changed the same lines")
    if not _keeps(merged, ours, theirs):
        return _conflict("the merge would drop a line")
    merged = _with_props(merged, _props(o_text))
    if not _fm_ok(merged):
        return _conflict("the merged front matter would not read")
    return _Verdict("merge", "added lines on both sides do not overlap", merged, o_text)


def _judge(vault: Vault, tomb: tombstone.Tombstone, copy: str, orig: str) -> _Verdict:
    """The checks in order: what the path allows, whether both files read, whether the copy
    adds nothing, whether it holds forgotten text, and last whether a merge exists."""
    if copy.startswith("events/"):
        raise _Decided("skip", "an event file: Keepfold reads its copies itself, nothing to do")
    if not copy.endswith(".md") or not copy.startswith(_folders()):
        raise _Decided("skip", "not a page or a me/ file: Keepfold does not merge it")
    c_text = _read_text(vault, copy, "copy")
    o_text = _read_text(vault, orig, "original", missing_ok=True)
    if o_text is not None and _strip(o_text) == _strip(c_text):
        raise _Decided("same", "the same text as the original")
    _refuse_forgotten(tomb, orig, c_text)
    if o_text is None:
        raise _Decided(
            "skip", "the original is gone; rename the copy to the original's name to keep it"
        )
    return _merge_verdict(vault, orig, o_text, c_text)


def _one(vault: Vault, tomb: tombstone.Tombstone, copy: str, orig: str) -> _Verdict:
    """The verdict on one conflict copy `copy` of the page `orig`."""
    try:
        return _judge(vault, tomb, copy, orig)
    except _Decided as decided:
        return decided.verdict


def _plan(vault: Vault, copies=None) -> list[dict]:
    """Every visible conflict copy with its verdict; `merge` rows also carry the merged text and
    the original's text it was made from. `plan` shows the rows without those two."""
    shown = sync_copies.find_visible(vault)[0] if copies is None else copies
    tomb = tombstone.read(vault) if shown else None
    return [
        {"copy": copy, "original": orig, **_one(vault, tomb, copy, orig)._asdict()}
        for copy, orig in shown
    ]


def plan(vault: Vault, copies=None) -> list[dict]:
    """What `resolve` would do with each conflict copy a report may name
    (`sync_copies.find_visible`; `copies`, its list, saves the walk): {copy, original, action,
    why}. Reads only; the merge runs in a temp folder."""
    return [
        {k: v for k, v in it.items() if k not in ("merged", "planned")}
        for it in _plan(vault, copies)
    ]


def _restamp(vault: Vault) -> None:
    """Props and Today.md as `keepfold undo` restamps them (the CLI's replay and today)."""
    from keepfold import cli

    with contextlib.redirect_stdout(io.StringIO()):
        cli.replay(dry_run=False, vault=vault)
        cli.today(vault=vault)


def _refuse_busy_repo(vault: Vault, dry_run: bool) -> None:
    """A repo in the middle of an operation (a merge, a rebase) takes no commit from us."""
    if not dry_run and session.git_choice()[0] and (busy := session.git_busy(vault.root)):
        raise VaultError(
            "invalid_argument",
            f"The vault repo is mid-operation ({busy}); finish or abort it in git first.",
        )


def _carry_out(vault: Vault, item: dict) -> str | None:
    """Do a `same` or `merge` item: the merged text over the original, then the copy removed.
    None when done, else why it was not applied."""
    try:
        if item["action"] == "merge":
            _apply(vault, item["original"], item["planned"], item["merged"])
        vault.remove(vault.root / item["copy"])
    except VaultError as e:
        return f"not applied ({e.code}); {CONFLICT_HINT}"
    return None


def resolve(vault: Vault, dry_run: bool = False) -> dict:
    """Apply `same` and `merge` under the vault lock, restamp, commit once (`keepfold: sync
    resolve`); leave `conflict` and `skip` untouched. `dry_run` writes nothing. {"applied":
    [{copy, original, action}], "left": [{copy, original, action, why}], "counts": {same,
    merge, conflict, skip, private}, "commit": sha or None, "dry_run"}. VaultError when the
    vault repo is mid-operation (finish or abort it in git first)."""
    _refuse_busy_repo(vault, dry_run)
    counts = dict.fromkeys(("same", "merge", "conflict", "skip"), 0)
    applied, left, commit = [], [], None
    with vault.lock():
        shown, hidden = sync_copies.find_visible(vault)
        items = _plan(vault, shown)
        mark = vault.writes
        for it in items:
            action, why = it["action"], it["why"]
            failure = None if dry_run or action not in APPLIED else _carry_out(vault, it)
            if failure:
                action, why = "skip", failure
            counts[action] += 1
            row = {"copy": it["copy"], "original": it["original"], "action": action}
            if action in APPLIED:
                applied.append(row)
            else:
                left.append({**row, "why": why})
        if applied and not dry_run:
            _restamp(vault)
            commit = session._commit(vault, COMMIT_MESSAGE, vault.wrote_since(mark))
        if not dry_run and (items or hidden):
            _record(vault, counts, hidden)
    return {
        "applied": applied,
        "left": left,
        "counts": {**counts, "private": hidden},
        "commit": commit,
        "dry_run": dry_run,
    }


def _record(vault: Vault, counts: dict[str, int], private: int) -> None:
    """Add this run's counts to HISTORY. It never fails the run it describes."""
    day = local_day(datetime.now(UTC))
    cells = (day, sum(counts.values()) + private, *counts.values(), private)
    try:
        vault.update_text(
            vault.root / HISTORY,
            lambda text: text + ",".join(map(str, cells)) + "\n",
            default=HISTORY_HEAD,
            cap=False,
        )
    except VaultError, OSError:
        log.exception("sync-conflicts.csv not written")


def _apply(vault: Vault, rel: str, planned: str, merged: str) -> None:
    """Write `merged` over the original `rel`, unless a hand edit changed it since the plan
    (`planned`, the text the merge was made against)."""
    path = vault.root / rel

    def change(text: str) -> str:
        if text != planned:
            raise VaultError("vault_locked", f"{Path(rel).name} changed while resolving")
        return merged

    vault.update_text(path, change)
