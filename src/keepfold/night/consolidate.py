"""The night's consolidation proposals: notes that say one thing ("these 5 notes say one thing,
merge?").

`groups` finds notes whose word sets overlap (Jaccard at least SIM, single link), MIN_GROUP to
MAX_GROUP of them; no model is needed. `merged` makes the one text they would become: every
distinct line of every note once, each ending in a [[link]] to the note it came from, a line
that is a command, unsafe or a secret left out. `run` logs one `merge_notes` card per group
(night.proposals.make_tidy: the diff, and a line of each note that must exist in it). Create
writes ONE new note linked to the originals; the originals stay, and the click is one session
`keepfold undo` takes back. A merge is never written before the click (the night log holds
proposals only), and night.tidy.room caps the cards."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from typing import NamedTuple

from keepfold import claims
from keepfold.night import proposals, tidy
from keepfold.textnorm import WORD_RE
from keepfold.vault import VaultError, is_private, secret_pattern

SIM = 0.6  # Jaccard of two notes' words
MIN_GROUP, MAX_GROUP = 3, 8  # a smaller group is no theme, a bigger one is loosely linked
MIN_WORDS = 6  # a note shorter than this is never merged
MIN_LINE = 8  # characters: a shorter line is not worth citing
MAX_TEXT = 3000  # characters of a merged note
RARE, RARE_MIN = (
    0.1,
    30,
)  # a word in more notes than this share (at least RARE_MIN) is no clue to a pair


class Page(NamedTuple):
    id: str
    title: str
    body: str
    words: frozenset[str]


def _pages(vault) -> list[Page]:
    out = []
    for path in sorted(vault.note_paths("note")):
        try:
            n = vault.read("note", path.stem)
        except VaultError:
            continue
        tags = n.fields.get("tags")
        if is_private(n) or (isinstance(tags, list) and "topic" in tags):
            continue
        words = frozenset(w for w in WORD_RE.findall(n.body.casefold()) if len(w) > 2)
        if len(words) >= MIN_WORDS:
            out.append(Page(n.id, str(n.fields.get("title") or n.id), n.body, words))
    return out


def groups(pages: list[Page]) -> list[list[Page]]:
    """The groups of notes that say one thing (module docstring), biggest first."""
    post = defaultdict(list)
    for i, p in enumerate(pages):
        for w in p.words:
            post[w].append(i)
    cap = max(RARE_MIN, int(len(pages) * RARE))
    root = list(range(len(pages)))

    def find(x: int) -> int:
        while root[x] != x:
            root[x] = root[root[x]]
            x = root[x]
        return x

    for i, p in enumerate(pages):
        shared = Counter(j for w in p.words if len(post[w]) <= cap for j in post[w] if j > i)
        for j, n in shared.items():
            q = pages[j]
            if n >= 3 and len(p.words & q.words) / len(p.words | q.words) >= SIM:
                root[find(j)] = find(i)
    by = defaultdict(list)
    for i, p in enumerate(pages):
        by[find(i)].append(p)
    return sorted(
        (g for g in by.values() if MIN_GROUP <= len(g) <= MAX_GROUP),
        key=lambda g: (-len(g), g[0].id),
    )


def _lines(p: Page) -> list[str]:
    """The text lines of a note (no heading, no bullet mark) worth merging."""
    out = []
    for raw in p.body.splitlines():
        s = raw.strip().removeprefix("- ").removeprefix("* ").strip()
        if (
            len(s) >= MIN_LINE
            and not s.startswith("#")
            and not (claims.unsafe(s) or claims.command(s) or secret_pattern(s))
        ):
            out.append(s)
    return out


def merged(group: list[Page]) -> tuple[list[tuple[str, str]], str]:
    """([(note id, line)] of each distinct line once, the merged note's text): a line ends in a
    [[link]] to its note; the text is cut at MAX_TEXT."""
    seen, kept, text = set(), [], ""
    for p in group:
        for s in _lines(p):
            key = claims.norm(s)
            piece = f"- {s} [[{p.id}]]\n"
            if key in seen or len(text) + len(piece) > MAX_TEXT:
                continue
            seen.add(key)
            kept.append((p.id, s))
            text += piece
    return kept, text


def run(vault, *, now: datetime | None = None, until: float | None = None, guard=None) -> Counter:
    """One tick: a card for each group `groups` finds, while `tidy.room` lasts. Counts
    {notes, groups, proposed}."""
    import time
    from contextlib import nullcontext

    pages = _pages(vault)
    found = groups(pages)
    out: Counter = Counter(notes=len(pages), groups=len(found))
    left = tidy.room(vault, now)
    for g in found:
        if left <= 0 or (until and time.monotonic() >= until):
            break
        kept, text = merged(g)
        quotes = [lines[0] for p in g if (lines := _lines(p))]  # one line of each note
        ids = [p.id for p in g]
        with guard or nullcontext():
            made = proposals.make_tidy(
                vault,
                "merge_notes",
                ids,
                sources=ids,
                quotes=quotes,
                before=" + ".join(p.title for p in g),
                after=" | ".join(s for _, s in kept),
                why=f"{len(g)} notes repeat the same lines",
                extra={"name": f"Merged: {g[0].title}"[:80], "merged": text},
                now=now,
            )
        left -= made is not None
        out["proposed"] += made is not None
    return out
