"""The Preferences block: preference, setup and personality lines ranked for a prompt."""

from __future__ import annotations

import sys

from keepfold import (
    claims,
    xray,
)
from keepfold.vault import (
    Vault,
)

from . import claimlines
from .claimlines import claim_items
from .matching import owner_first, terms

__all__ = [
    "VEC_CACHE",
    "PREF_NEAR",
    "PREF_DROP",
    "PERSONALITY_HEADINGS",
    "GENERAL_SECTIONS",
    "warm",
    "_VECS",
    "_VECS_OF",
    "similarity",
    "pref_rows",
]


VEC_CACHE = 5000  # line vectors kept for a long-running server; past it the cache starts over

# Q4b: a preference line under semantic.min_cos() still counts as a match by meaning when its
# cosine is within PREF_NEAR of the prompt's best line and at most PREF_DROP under the floor
# (loop eval, must-serve of 37: bge-small 25 -> 30, EmbeddingGemma 29 -> 33)
PREF_NEAR, PREF_DROP = 0.05, 0.12

# phase4-wiki §7.2: the me/personality.md sections keepfold_context serves, by scope
PERSONALITY_HEADINGS = {
    "all": ("communication", "how i think"),
    "communication": ("communication",),
    "learning": ("how i think",),
}

# Sections that say how to work with the user in any chat; when no line matches the prompt,
# these lead, and situational ones (Projects, Coursework, …) wait for a match.
GENERAL_SECTIONS = ("communication", "working with ai", "learning", "how i think")


def warm() -> bool:
    """Has this process loaded the embedder (`similarity` can rank by meaning)?"""
    return getattr(sys.modules.get("keepfold.semantic"), "_embedder", None) is not None


_VECS: dict = {}  # line text -> unit vector, from the embedder in _VECS_OF[0]
_VECS_OF: list = [None]


def similarity(prompt: str, texts: list[str]) -> list[float] | None:
    """Cosine of `prompt` to each of `texts` with the bge embedder, only if this process has it
    loaded already (the MCP server's warm-up): it never imports keepfold.semantic, so the prime
    hook stays light, and never loads a model. None when it is not warm or fails."""
    sem = sys.modules.get("keepfold.semantic")
    embed = getattr(sem, "_embedder", None)
    if embed is None:
        return None
    try:
        if _VECS_OF[0] is not embed or len(_VECS) > VEC_CACHE:
            _VECS.clear()
            _VECS_OF[0] = embed
        if new := [t for t in dict.fromkeys(texts) if t not in _VECS]:
            _VECS.update(zip(new, sem._embed(embed, new), strict=True))
        q = sem._embed(embed, [sem.QUERY_PREFIX + prompt])[0]
        return [float(_VECS[t] @ q) for t in texts]
    except Exception:  # a model error must never cost the prime: word overlap serves
        return None


def pref_rows(
    vault: Vault,
    prompt: str,
    served: dict,
    today: str,
    pinned: list[str],
    withheld: set[str] = frozenset(),
    allow=None,
    ids: dict | None = None,
    xs: dict | None = None,
    back: dict | None = None,
    use: dict | None = None,
    meaning: bool = True,
) -> list[list]:
    """The preference, setup and personality lines as prime ranks them for `prompt`, best first:
    [-match, situational?, -served score, "- [Section] line", labelled?, "Section: text", id].
    Never a `pinned` line again, a `withheld` page, a section `allow(page, heading)` (an
    agent profile, access.scope_section) refuses, or an X-ray muted claim; X-ray pins lead.
    `ids` (claim_ids) and `xs` (xray.settings) are read when not given. R13b: of lines that
    rank equal, the one that came back latest (`back`: `^c-…` id -> review.reinforced's last
    day) goes first, and one that never came back after it; G5b-4: then, inside a section, the
    more used (`use`: `use_order`). `meaning` False: by words even with a warm embedder."""
    ids = claimlines.claim_ids(vault) if ids is None else ids
    xs = xray.settings(vault) if xs is None else xs
    want = terms(prompt)
    rows = []  # [-prompt match, situational?, -served score, line, labelled, text, id]; stable
    seen = {claims.norm(ln) for ln in pinned}  # a pinned line is not repeated
    for page, keep in (
        ("preferences", lambda h: True),
        ("setup", lambda h: True),
        ("personality", lambda h: h in PERSONALITY_HEADINGS["all"]),
    ):
        if page in withheld:
            continue
        ok = keep if allow is None else (lambda h, k=keep, p=page: k(h) and allow(p, h))
        for head, _, items in claim_items(vault, page, ok, served, today, ids, xs["mute"], use):
            name = head[3:].strip()
            for score, line, lab, cid in items:  # a section name match counts (my presentation)
                bare = line[2:].removesuffix(" (ask)")
                if claims.norm(bare) in seen:
                    continue
                text = f"{name} {line}".lower()
                rows.append(
                    [
                        -sum(t in text for t in want),
                        name.lower() not in GENERAL_SECTIONS,
                        -score,
                        f"- [{name}] {line[2:]}",
                        lab,
                        f"{name}: {bare}",
                        cid,
                    ]
                )
    # by meaning when this process's embedder is warm: cosine times the tier weight, a line
    # under semantic.min_cos() counting as no match; else by the prompt words a line shares
    if meaning and rows and (sims := similarity(prompt, [r[5] for r in rows])) is not None:
        floor = sys.modules["keepfold.semantic"].min_cos()
        # a short line scores under the floor tuned on pages, so the best lines count too
        near = max(floor - PREF_DROP, max(sims) - PREF_NEAR)
        for r, s in zip(rows, sims, strict=True):  # r[0] < 0: it shares a prompt word
            hit = s >= floor or s >= near or r[0] < 0
            r[0] = s * r[2] / 0.5 if hit else 0  # r[2] / 0.5: -1, or -ASK_WEIGHT
    for r in rows:  # the owner's X-ray pins lead, still within the preferences cap
        if r[6] in xs["pin"]:
            r[0] = float("-inf")
    if back:  # stable sorts: ties stay as they were unless a line came back
        rows.sort(key=lambda r: back.get(r[6], ""), reverse=True)
    rows.sort(key=lambda r: r[:3])
    return owner_first(
        rows, lambda r: r[5].partition(": ")[0], lambda r: r[4], lambda r: r[0] == float("-inf")
    )
