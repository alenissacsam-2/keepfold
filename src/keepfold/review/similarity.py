"""How close two lines are, and which live line a new one most likely updates. Cosine from the
bge embedder only while this process has it loaded (never loaded or downloaded here), else word
overlap. `collision` is keepfold_patch's `possible_update_of`; `still_guessed` lets prime.held
check a recorded guess again."""

from __future__ import annotations

import sys

from keepfold import claims

from . import claim_rows, facts, limits

__all__ = (
    "_VECS",
    "_VECS_OF",
    "_warm",
    "scorer",
    "collision",
    "_updates",
    "still_guessed",
    "_by_meaning",
)


_VECS: dict = {}  # normalised line -> unit vector, from the embedder in _VECS_OF[0]
_VECS_OF: list = [None]


def _warm(texts: list[str]) -> list | None:
    """Unit vectors of `texts` from the bge embedder, only while this process has it in memory
    (`semantic.loaded_embedder`): never imports keepfold.semantic, loads a model or restarts its
    idle clock (M3). None when not in memory or it fails."""
    sem = sys.modules.get("keepfold.semantic")
    embed = sem.loaded_embedder() if sem is not None else None
    if embed is None:
        return None
    try:
        if _VECS_OF[0] is not embed or len(_VECS) > 20000:
            _VECS.clear()
            _VECS_OF[0] = embed
        if new := [t for t in dict.fromkeys(texts) if t not in _VECS]:
            _VECS.update(zip(new, sem._embed(embed, new), strict=True))
        return [_VECS[t] for t in texts]
    except Exception:  # a model error must never cost the write or the view: words serve
        return None


def scorer(texts: list[str]):
    """(score(i, j), cut) over `texts`: cosine and COS with a warm embedder, else the Jaccard
    of `_bag`s and JACCARD. A pair scoring at least `cut` says about the same thing; an
    `apart` pair scores 0."""
    bags = [facts._bag(t) for t in texts]

    def off(i: int, j: int) -> bool:
        return bool(bags[i] - bags[j]) and bool(bags[j] - bags[i])

    vecs = _warm([claims.norm(t) for t in texts])
    if vecs is not None:
        return (lambda i, j: 0.0 if off(i, j) else float(vecs[i] @ vecs[j])), limits.COS
    return (
        lambda i, j: 0.0 if off(i, j) else len(bags[i] & bags[j]) / (len(bags[i] | bags[j]) or 1)
    ), limits.JACCARD


def collision(vault, page: str, text: str, today: str) -> dict | None:
    """The live line of a non-private claim page that `text`, a line about to be appended to
    me/<page>, most likely updates: {page, id, text (raw note text), apart}, or None. By words
    (`_bag`'s Jaccard at JACCARD) on any page, as a line pinned to Core says the same as its
    preferences copy (on a tie, `page`'s own); else by meaning (`_by_meaning`) on `page` alone:
    a goal never updates a fact, nor a preference (bench w5: a goal naming the employer hid "I
    work at …"). An `apart` guess is left to the agent: `settle` never retires either line."""
    hidden = claim_rows._private(vault)
    live = [r for r in claims.rows(vault) if claims.is_live(r, today) and r["page"] not in hidden]
    if not claims.norm(text) or (k := _updates(text, page, live)) is None:
        return None
    return {
        "page": live[k]["page"],
        "id": live[k]["id"],
        "text": live[k]["text"],
        "apart": facts.apart(text, live[k]["text"]),
    }


def _updates(text: str, page: str, live: list[dict]) -> int | None:
    """`collision`'s rule: the index of the row of `live` that `text`, a line of me/<page>,
    most likely updates, or None."""
    if not live:
        return None
    new = facts._bag(text)
    words = [len(new & b) / (len(new | b) or 1) for b in map(facts._bag, (r["text"] for r in live))]
    k = max(range(len(live)), key=lambda k: (words[k], live[k]["page"] == page))
    if words[k] >= limits.JACCARD:
        return k
    own = [k for k, r in enumerate(live) if r["page"] == page]
    m = _by_meaning(text, [live[k]["text"] for k in own])
    return None if m is None else own[m]


def still_guessed(old: tuple, new: tuple, live: list[dict]) -> bool:
    """Would `collision` still pair (page, id) `new` with `old` among the `live` rows (`new`
    left out)? A recorded guess the rule no longer makes (one from before 5 Dec, or by meaning
    with no model in memory) holds nothing back (prime.held)."""
    line = next((r["text"] for r in live if (r["page"], r["id"]) == new), None)
    rest = [r for r in live if (r["page"], r["id"]) != new]
    k = None if line is None else _updates(line, new[0], rest)
    return k is not None and (rest[k]["page"], rest[k]["id"]) == old


def _by_meaning(text: str, olds: list[str]) -> int | None:
    """The index of the line of `olds` that the loaded model puts at least its own cut
    (semantic.Fusion.update) from `text` and MARGIN ahead of the next line, counting only lines
    whose cosine means something to it (semantic.cosine_counts: bge-small reads no Devanagari,
    Malayalam or Han, and scores any two such lines 0.7-0.97); None without a warm model."""
    sem = sys.modules.get("keepfold.semantic")
    cut = sem.fusion().update if sem is not None else None
    if cut is None or not sem.cosine_counts(text):
        return None
    idx = [i for i, t in enumerate(olds) if sem.cosine_counts(t)]
    vecs = _warm([claims.norm(t) for t in (text, *(olds[i] for i in idx))]) if idx else None
    if vecs is None:
        return None
    cos = sorted(
        ((float(vecs[0] @ v), i) for v, i in zip(vecs[1:], idx, strict=True)), reverse=True
    )
    # a guess holds the older line back until Review (prime.held), so a weak one is no guess:
    # under the cut, or as close to another line of the page (no telling which one it updates)
    if cos[0][0] < cut or (len(cos) > 1 and cos[0][0] - cos[1][0] < limits.MARGIN):
        return None
    return cos[0][1]
