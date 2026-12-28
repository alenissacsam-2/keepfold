"""Replacing matches with "[forgotten]" inside parsed JSON, JSONL files and text files, one file
at a time: checked outside the vault lock, read again and replaced under it through
keepfold.vault's atomic write, so AI apps' writes never wait for a whole sweep."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from keepfold import tombstone
from keepfold.vault import Vault

__all__ = (
    "MARK",
    "FOLD",
    "KEEP",
    "_scrub",
    "_lines",
    "_line",
    "_write",
    "_rewrite",
    "_cache_fix",
    "_would",
)


MARK = "[forgotten]"
# event fields kept as written (the fold's ids, the server-stamped fields): one list, shared
# with the redaction every event read makes
FOLD, KEEP = tombstone.FOLD, tombstone.KEEP


UNREAD = [0]  # files a sweep could not read (not UTF-8, not JSON): `sweep._walk` counts and resets


def unread() -> None:
    UNREAD[0] += 1


def _scrub(v, pat: Any, hashes=frozenset(), keep=frozenset()):  # pat: a regex or a `sweep.Matcher`
    """`v` with each match of `pat` in a string replaced by MARK, a string that is one of
    `hashes` replaced (in a list: dropped) and a dict entry keyed by a match dropped; the
    values of dict keys in `keep` stay as they are."""
    if isinstance(v, str):
        return MARK if v in hashes else (pat.sub(MARK, v) if pat else v)
    if isinstance(v, list):
        return [_scrub(x, pat, hashes, keep) for x in v if not (isinstance(x, str) and x in hashes)]
    if isinstance(v, dict):
        return {
            k: x if k in keep else _scrub(x, pat, hashes, keep)
            for k, x in v.items()
            if k not in hashes and not (pat and pat.search(k))
        }
    return v


def _lines(path: Path, fix, needles=None) -> tuple[str, int] | None:
    """Each line of a JSONL file through `fix` (a parsed object -> new object; an unparsable
    line is passed as its text); (new text, lines changed), None when unreadable or when it
    holds none of `needles` (`_needles`)."""
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError, UnicodeDecodeError:
        unread()  # its words cannot be checked: the receipt says so
        return None
    if needles is not None and not any(n in text.casefold() for n in needles):
        return None
    out, n = [], 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        if (new := _line(body, fix)) != body:
            n += 1
            line = new + line[len(body) :]
        out.append(line)
    return "".join(out), n


def _line(body: str, fix) -> str:
    """One JSONL line (no line end) through `fix`, as `_lines` takes it; the same text when
    unchanged."""
    try:
        obj = json.loads(body)
    except ValueError:
        obj = body
    if (new := fix(obj)) == obj:
        return body
    return (
        new if isinstance(new, str) else json.dumps(new, ensure_ascii=False, separators=(",", ":"))
    )


def _write(vault: Vault, path: Path, text: str) -> None:
    vault._atomic_write(path, text)  # a vault file or a chat transcript: temp file, os.replace


def _would(plan: list | None, store: str, path: Path | None, n: int | None = None) -> None:
    """A dry run's record of a place a sweep would change (`plan`, a list; None: a real run, which
    records nothing). `n`: the lines or entries that would change, None when not counted."""
    if plan is not None:
        plan.append({"store": store, "path": path, "n": n})


def _rewrite(vault: Vault, p: Path, fix, needles, *, plan: list | None = None, store="file") -> int:
    """A JSONL file of the vault through `_lines`: checked outside the vault lock (most files
    hold nothing), then read again and replaced under it, so AI apps' writes wait for one
    file at most, never the whole sweep. Lines changed. A dry run (`plan`) only records it."""
    if not ((got := _lines(p, fix, needles)) and got[1]):
        return 0
    if plan is not None:
        _would(plan, store, p, got[1])
        return got[1]
    with vault.lock():
        if (got := _lines(p, fix)) and got[1]:  # again: it may have grown meanwhile
            _write(vault, p, got[0])
            return got[1]
    return 0


def _cache_fix(pat, hashes):
    """`_lines`'s fix for a .keepfold JSONL cache: an object scrubbed, a bare text swept. A
    recall-log row (`query` and `ids`) whose ids lost a forgotten page found it, so its query
    goes whole too: a lone name asked for is in no phrase `pat` holds."""

    def fix(o):
        if isinstance(o, str):
            return pat.sub(MARK, o) if pat else o
        new = _scrub(o, pat, hashes)
        if (
            isinstance(o, dict)
            and "query" in o
            and isinstance(o.get("ids"), list)
            and new.get("ids") != o["ids"]
        ):
            new["query"] = MARK
        return new

    return fix
