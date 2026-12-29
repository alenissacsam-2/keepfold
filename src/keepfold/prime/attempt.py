"""The Attempt first line: a todo or attempted problem note the prompt names.

One line, never a gate (forced work before AI help did worse in the study it rests on). Its block
comes out of the preferences cap, so the prime budget stays the same. Part of `keepfold.prime`.
"""

from __future__ import annotations

import re
from pathlib import Path

from keepfold.index import _edge_targets
from keepfold.vault import ID_RE, Vault, VaultError, is_private

__all__ = [
    "ATTEMPT_HEAD",
    "ATTEMPT",
    "_LC_ID",
    "_LC_URL",
    "_FRONT_FIELD",
    "named_problem",
    "attempt_line",
]

ATTEMPT_HEAD = "Attempt first"
ATTEMPT = (
    "[[{id}]] is {status}: before solving, ask once for their approach (pattern and "
    "complexity) in a sentence or two and grade it with keepfold_grade(item_type="
    "'application', problem='{id}'{concept}); if they say just show me, solve it."
)
_LC_ID = re.compile(r"\blc-\d+\b")
_LC_URL = re.compile(r"leetcode\.(?:com|cn)/problems/([a-z0-9-]+)")
_FRONT_FIELD = re.compile(r"""^(title|url):[ \t]*["']?(.*?)["']?[ \t\r]*$""", re.MULTILINE)


def _problem_score(stem: str, front: str, ids: set[str], slugs: set[str], low: str) -> int:
    """How well the prompt `low` names the problem note `stem` whose front matter text is
    `front`: 10,000 for its id, 5,000 for its LeetCode URL slug, the title's length for a title
    of 2+ words in the prompt, else 0."""
    f = dict(_FRONT_FIELD.findall(front))
    if stem in ids:
        return 10_000
    if set(_LC_URL.findall(f.get("url", "").lower())) & slugs:
        return 5_000
    title = f.get("title", "").strip().lower()
    if len(title.split()) > 1 and re.search(rf"(?<!\w){re.escape(title)}(?!\w)", low):
        return len(title)
    return 0


_FRONTS: dict[Path, tuple[tuple[int, int], str]] = {}  # path -> (mtime_ns, size), its front matter


def _front(path: Path) -> str | None:
    """`path`'s front matter text, re-read only when its mtime or size changed: a prime visits
    every problem note, and a vault holds hundreds (None: unreadable).
    shortcut: entries of deleted notes stay, a few hundred bytes each, until the process ends."""
    try:
        st = path.stat()
        key = (st.st_mtime_ns, st.st_size)
        if (hit := _FRONTS.get(path)) and hit[0] == key:
            return hit[1]
        front = path.read_text(encoding="utf-8").split("\n---", 1)[0]
    except OSError, UnicodeDecodeError:
        return None
    _FRONTS[path] = key, front
    return front


def _best_problem(vault: Vault, low: str) -> str | None:
    """The id of the problem note the prompt `low` names best, else None. It regex-reads each
    front matter and parses only the match: YAML-parsing ~300 problems takes seconds, past the
    prime hook's budget."""
    ids, slugs = set(_LC_ID.findall(low)), set(_LC_URL.findall(low))
    best, rank = None, 0
    for path in sorted(p for d in Vault.dirs("problem") for p in (vault.root / d).glob("*.md")):
        if (front := _front(path)) is None:
            continue
        r = _problem_score(path.stem, front, ids, slugs, low)
        if r > rank:
            best, rank = path.stem, r
    return best


def named_problem(vault: Vault, prompt: str):
    """The `todo` or `attempted` problem note the prompt names by id (`lc-<n>`), LeetCode URL
    slug or title (2+ words; the longest match wins), else None."""
    best = _best_problem(vault, prompt.lower())
    try:
        note = vault.read("problem", best) if best else None
    except VaultError:
        return None
    return (
        note
        if note and note.fields.get("status") in ("todo", "attempted") and not is_private(note)
        else None
    )


def attempt_line(note) -> str:
    """The Attempt first line for a named problem note (ids and status only, no note text)."""
    cs = _edge_targets(note.fields.get("concepts") or [])
    concept = f", concept='{cs[0]}'" if cs and ID_RE.fullmatch(cs[0]) else ""
    return ATTEMPT.format(id=note.id, status=note.fields["status"], concept=concept)
