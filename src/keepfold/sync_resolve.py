"""G15, two-device merge: resolve the conflict copies a sync tool (Syncthing, OneDrive, Dropbox)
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

Every write and removal goes through keepfold.vault. Private pages' copies are never read or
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
from pathlib import Path

from keepfold import session, sync_copies, tombstone
from keepfold.vault import Vault, VaultError, _load_fm, _split

log = logging.getLogger(__name__)

PROPS = re.compile(r"keepfold_(?:status|next)[ \t]*:")
TOP_KEY = re.compile(r"([A-Za-z_][\w-]*)[ \t]*:")
MERGE_TIMEOUT_S = 30
CONFLICT_HINT = "open both, keep what you want in the original, delete the copy"
COMMIT_MESSAGE = "keepfold: sync resolve"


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
    stem = Path(rel).stem
    if tomb.page(rel) or tomb.redact(stem) != stem or tomb.redact(text, lines=True) != text:
        return True
    if rel.startswith("me/"):
        from keepfold import claims

        return any(tomb.claim(r["page"], r["id"]) for r in claims.parse(stem, text))
    return False


def _folders() -> tuple[str, ...]:
    """Where pages live, as prefixes: the kind folders (me/ among them) and the chat archive;
    browse pages are Keepfold's day pages, left out."""
    return tuple(d + "/" for k in Vault.KIND_DIRS if k != "browse" for d in Vault.dirs(k))


def _one(vault: Vault, tomb, copy: str, orig: str) -> tuple[str, str, str | None, str | None]:
    """(action, why, the merged text, the original's text it was made from) of one copy; the
    last two are None unless the action is `merge`."""
    if copy.startswith("events/"):
        return "skip", "an event file: Keepfold reads its copies itself, nothing to do", None, None
    if not copy.endswith(".md") or not copy.startswith(_folders()):
        return "skip", "not a page or a me/ file: Keepfold does not merge it", None, None
    try:
        c_raw = (vault.root / copy).read_bytes()
    except OSError:
        return "skip", "the copy cannot be read", None, None
    c_text = _decode(c_raw)
    if c_text is None:
        return "skip", "the copy is not UTF-8 text", None, None
    try:
        o_raw = (vault.root / orig).read_bytes()
    except FileNotFoundError:
        o_raw = None
    except OSError:
        return "skip", "the original cannot be read", None, None
    if o_raw is not None:
        o_text = _decode(o_raw)
        if o_text is None:
            return "skip", "the original is not UTF-8 text", None, None
        if _strip(o_text) == _strip(c_text):
            return "same", "the same text as the original", None, None
    if tomb.missing:
        return (
            "skip",
            (
                "this device lacks a key for something you forgot, so it cannot tell "
                "whether the copy holds it"
            ),
            None,
            None,
        )
    if _forgotten(tomb, orig, c_text):
        return "skip", "holds text you forgot", None, None
    if o_raw is None:
        return (
            "skip",
            "the original is gone; rename the copy to the original's name to keep it",
            None,
            None,
        )
    base, why = _base(vault, orig)
    if base is None:
        return "conflict", f"{why}; {CONFLICT_HINT}", None, None
    ours, theirs, root = _strip(o_text), _strip(c_text), _strip(base)
    if not (_insert_only(root, ours) and _insert_only(root, theirs)):
        return (
            "conflict",
            (
                "one side lacks or changes lines this device saved, so Keepfold "
                f"cannot tell which is newer; {CONFLICT_HINT}"
            ),
            None,
            None,
        )
    merged = _merge(vault, ours, root, theirs)
    if merged is None:
        return "conflict", f"both devices changed the same lines; {CONFLICT_HINT}", None, None
    if not _keeps(merged, ours, theirs):
        return "conflict", f"the merge would drop a line; {CONFLICT_HINT}", None, None
    merged = _with_props(merged, _props(o_text))
    if not _fm_ok(merged):
        return "conflict", f"the merged front matter would not read; {CONFLICT_HINT}", None, None
    return "merge", "added lines on both sides do not overlap", merged, o_text


def _plan(vault: Vault, copies=None) -> list[dict]:
    shown = sync_copies.find_visible(vault)[0] if copies is None else copies
    tomb = tombstone.read(vault) if shown else None
    out = []
    for copy, orig in shown:
        action, why, merged, planned = _one(vault, tomb, copy, orig)
        out.append(
            {
                "copy": copy,
                "original": orig,
                "action": action,
                "why": why,
                "merged": merged,
                "planned": planned,
            }
        )
    return out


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


def resolve(vault: Vault, dry_run: bool = False) -> dict:
    """Apply `same` and `merge` under the vault lock, restamp, commit once (`keepfold: sync
    resolve`); leave `conflict` and `skip` untouched. `dry_run` writes nothing. {"applied":
    [{copy, original, action}], "left": [{copy, original, action, why}], "counts": {same,
    merge, conflict, skip, private}, "commit": sha or None, "dry_run"}. VaultError when the
    vault repo is mid-operation (finish or abort it in git first)."""
    if not dry_run and session.git_choice()[0] and (busy := session.git_busy(vault.root)):
        raise VaultError(
            "invalid_argument",
            f"The vault repo is mid-operation ({busy}); finish or abort it in git first.",
        )
    counts = dict.fromkeys(("same", "merge", "conflict", "skip"), 0)
    applied, left, commit = [], [], None
    with vault.lock():
        shown, hidden = sync_copies.find_visible(vault)
        items = _plan(vault, shown)
        mark = vault.writes
        for it in items:
            action, copy, orig = it["action"], it["copy"], it["original"]
            if action in ("same", "merge") and not dry_run:
                try:
                    if action == "merge":
                        _apply(vault, orig, it["planned"], it["merged"])
                    vault.remove(vault.root / copy)
                except VaultError as e:
                    action, it["why"] = "skip", f"not applied ({e.code}); {CONFLICT_HINT}"
            counts[action] += 1
            if action in ("same", "merge"):
                applied.append({"copy": copy, "original": orig, "action": action})
            else:
                left.append({"copy": copy, "original": orig, "action": action, "why": it["why"]})
        if applied and not dry_run:
            _restamp(vault)
            commit = session._commit(vault, COMMIT_MESSAGE, vault.wrote_since(mark))
    return {
        "applied": applied,
        "left": left,
        "counts": {**counts, "private": hidden},
        "commit": commit,
        "dry_run": dry_run,
    }


def _apply(vault: Vault, rel: str, planned: str, merged: str) -> None:
    """Write `merged` over the original `rel`, unless a hand edit changed it since the plan
    (`planned`, the text the merge was made against)."""
    path = vault.root / rel

    def change(text: str) -> str:
        if text != planned:
            raise VaultError("vault_locked", f"{Path(rel).name} changed while resolving")
        return merged

    vault.update_text(path, change)
