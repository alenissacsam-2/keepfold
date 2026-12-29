"""The Preferences block: the preference, setup and personality lines ranked for a prompt.

Lines rank by the prompt words they share, or, when this process has already loaded the
embedder, by meaning (`similarity`); this module never imports `keepfold.semantic` itself, so the
prime hook stays light. Part of `keepfold.prime`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys

from keepfold import claims, xray
from keepfold.vault import Vault

from . import claimlines, matching

__all__ = [
    "PATH",
    "VEC_CACHE",
    "PREF_NEAR",
    "PREF_DROP",
    "PERSONALITY_HEADINGS",
    "GENERAL_SECTIONS",
    "warm",
    "_VECS",
    "_VECS_OF",
    "drop",
    "similarity",
    "pref_rows",
]

PATH = ".keepfold/pref-vec.json"  # device-local cache of the line vectors, like toolkit-vec.json
VEC_CACHE = 5000  # line vectors kept for a long-running server; past it the cache starts over
# A preference line under semantic.min_cos() still counts as a match by meaning when its cosine is
# within PREF_NEAR of the prompt's best line and at most PREF_DROP under the floor (measured on the
# loop eval's must-serve cases: bge-small 25 -> 30, EmbeddingGemma 29 -> 33)
PREF_NEAR, PREF_DROP = 0.05, 0.12
# the me/personality.md sections keepfold_context serves, by scope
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


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def _disk(vault: Vault, preset: str) -> dict:
    """{text hash: base64 float32 unit vector} saved for this model; {} when none or unreadable."""
    try:
        data = json.loads((vault.root / PATH).read_text("utf-8"))
    except OSError, ValueError:
        return {}
    rows = data.get("rows") if isinstance(data, dict) and data.get("model") == preset else None
    return rows if isinstance(rows, dict) else {}


def _fill(sem, embed, vault: Vault | None, new: list[str], texts: list[str]) -> None:
    """Put a vector in `_VECS` for each of `new`: from the saved cache when its text hash is
    there, else embedded and saved (so only a new or edited line ever costs an embed). The file
    keeps the rows of `texts` only: a line that is gone leaves it at the next write."""
    import numpy as np

    preset = str(getattr(embed, "preset", "fake"))
    rows = _disk(vault, preset) if vault else {}
    todo = []
    for t in new:
        try:
            _VECS[t] = np.frombuffer(base64.b64decode(rows[_hash(t)]), dtype=np.float32)
        except KeyError, ValueError, TypeError:
            todo.append(t)
    if not todo:
        return
    for t, v in zip(todo, sem._embed(embed, todo), strict=True):
        _VECS[t] = v
        rows[_hash(t)] = base64.b64encode(v.astype(np.float32).tobytes()).decode()
    if vault:
        keep = {_hash(t): rows[_hash(t)] for t in texts if _hash(t) in rows}
        vault.write_text(vault.root / PATH, json.dumps({"model": preset, "rows": keep}))


def drop(vault: Vault) -> None:
    """Delete the saved vectors and this process's copy (a forget: no vector outlives its line)."""
    _VECS.clear()
    vault.remove(vault.root / PATH)


def similarity(prompt: str, texts: list[str], vault: Vault | None = None) -> list[float] | None:
    """Cosine of `prompt` to each of `texts` with the bge embedder, only if this process has it
    loaded already (the MCP server's warm-up): it never imports keepfold.semantic, so the prime
    hook stays light, and never loads a model. None when it is not warm or fails. With `vault`,
    line vectors come from (and new ones go to) the device-local `.keepfold/pref-vec.json`."""
    sem = sys.modules.get("keepfold.semantic")
    embed = getattr(sem, "_embedder", None)
    if embed is None:
        return None
    try:
        if _VECS_OF[0] is not embed or len(_VECS) > VEC_CACHE:
            _VECS.clear()
            _VECS_OF[0] = embed
        if new := [t for t in dict.fromkeys(texts) if t not in _VECS]:
            _fill(sem, embed, vault, new, texts)
        q = sem._embed(embed, [sem.QUERY_PREFIX + prompt])[0]
        return [float(_VECS[t] @ q) for t in texts]
    except Exception:  # a model error must never cost the prime: word overlap serves
        return None


def _page_rows(
    vault: Vault, page: str, keep, want: set[str], *, served, today, seen, ids, mute, use
) -> list[list]:
    """One page's lines as ranking rows (`pref_rows` says how a row reads); a section name match
    counts for the prompt. `keep(heading)`: does the section count?"""
    rows = []
    for head, _, items in claimlines.claim_items(vault, page, keep, served, today, ids, mute, use):
        name = head[3:].strip()
        for score, line, lab, cid in items:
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
    return rows


def _preference_rows(
    vault: Vault, want: set[str], *, served, today, seen, withheld, allow, ids, mute, use
) -> list[list]:
    """The ranking rows of the preferences, setup and personality pages, in page order (the
    sorts that follow are stable, so ties keep it)."""
    rows = []
    for page, keep in (
        ("preferences", lambda h: True),
        ("setup", lambda h: True),
        ("personality", lambda h: h in PERSONALITY_HEADINGS["all"]),
    ):
        if page in withheld:
            continue
        ok = keep if allow is None else (lambda h, k=keep, p=page: k(h) and allow(p, h))
        rows += _page_rows(
            vault,
            page,
            ok,
            want,
            served=served,
            today=today,
            seen=seen,
            ids=ids,
            mute=mute,
            use=use,
        )
    return rows


def _rank_by_meaning(rows: list[list], prompt: str, vault: Vault) -> None:
    """Re-rank `rows` in place when this process's embedder is warm: cosine times the tier
    weight, a line under semantic.min_cos() counting as no match; else the prompt words a line
    shares stay its rank."""
    if (sims := similarity(prompt, [r[5] for r in rows], vault)) is None:
        return
    floor = sys.modules["keepfold.semantic"].min_cos()
    # a short line scores under the floor tuned on pages, so the best lines count too
    near = max(floor - PREF_DROP, max(sims) - PREF_NEAR)
    for r, s in zip(rows, sims, strict=True):  # r[0] < 0: it shares a prompt word
        hit = s >= floor or s >= near or r[0] < 0
        r[0] = s * r[2] / 0.5 if hit else 0  # r[2] / 0.5: -1, or -ASK_WEIGHT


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
    `ids` (claim_ids) and `xs` (xray.settings) are read when not given. Of lines that rank
    equal, the one that came back latest (`back`: `^c-…` id -> review.reinforced's last day)
    goes first, and one that never came back after it; then, inside a section, the more used
    (`use`: `use_order`). `meaning` False: by words even with a warm embedder."""
    ids = claimlines.claim_ids(vault) if ids is None else ids
    xs = xray.settings(vault) if xs is None else xs
    seen = {claims.norm(ln) for ln in pinned}  # a pinned line is not repeated
    rows = _preference_rows(
        vault,
        matching.terms(prompt),
        served=served,
        today=today,
        seen=seen,
        withheld=withheld,
        allow=allow,
        ids=ids,
        mute=xs["mute"],
        use=use,
    )
    if meaning and rows:
        _rank_by_meaning(rows, prompt, vault)
    for r in rows:  # the owner's X-ray pins lead, still within the preferences cap
        if r[6] in xs["pin"]:
            r[0] = float("-inf")
    if back:  # stable sorts: ties stay as they were unless a line came back
        rows.sort(key=lambda r: back.get(r[6], ""), reverse=True)
    rows.sort(key=lambda r: r[:3])
    return matching.owner_first(
        rows, lambda r: r[5].partition(": ")[0], lambda r: r[4], lambda r: r[0] == float("-inf")
    )
