"""The Attempt first line: a todo or attempted problem note the prompt names."""

from __future__ import annotations

import re

from keepfold.index import _edge_targets
from keepfold.vault import (
    ID_RE,
    Vault,
    VaultError,
    is_private,
)

__all__ = [
    "ATTEMPT_HEAD",
    "ATTEMPT",
    "_LC_ID",
    "_LC_URL",
    "_FRONT_FIELD",
    "named_problem",
    "attempt_line",
]


# ideas-r2 #2: one line, never a gate (forced work before AI help did worse, IZA DP 18338).
# Its block comes out of the preferences cap, so the prime budget stays the same.
ATTEMPT_HEAD = "Attempt first"
ATTEMPT = (
    "[[{id}]] is {status}: before solving, ask once for their approach (pattern and "
    "complexity) in a sentence or two and grade it with keepfold_grade(item_type="
    "'application', problem='{id}'{concept}); if they say just show me, solve it."
)

_LC_ID = re.compile(r"\blc-\d+\b")
_LC_URL = re.compile(r"leetcode\.(?:com|cn)/problems/([a-z0-9-]+)")
_FRONT_FIELD = re.compile(r"""^(title|url):[ \t]*["']?(.*?)["']?[ \t\r]*$""", re.MULTILINE)


def named_problem(vault: Vault, prompt: str):
    """ideas-r2 #2: the `todo` or `attempted` problem note the prompt names by id (`lc-<n>`),
    LeetCode URL slug or title (2+ words; the longest match wins), else None. It regex-reads
    each front matter and parses only the match: YAML-parsing ~300 problems takes seconds,
    past the prime hook's budget."""
    low = prompt.lower()
    ids, slugs = set(_LC_ID.findall(low)), set(_LC_URL.findall(low))
    folder = vault.root / Vault.KIND_DIRS["problem"]
    best, rank = None, 0
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        try:
            front = path.read_text(encoding="utf-8").split("\n---", 1)[0]
        except OSError, UnicodeDecodeError:
            continue
        f = dict(_FRONT_FIELD.findall(front))
        title = f.get("title", "").strip().lower()
        r = (
            10_000
            if path.stem in ids
            else 5_000
            if set(_LC_URL.findall(f.get("url", "").lower())) & slugs
            else len(title)
            if len(title.split()) > 1 and re.search(rf"(?<!\w){re.escape(title)}(?!\w)", low)
            else 0
        )
        if r > rank:
            best, rank = path.stem, r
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
