"""Confusion pairs: concept A is often mixed up with concept B. A pure fold over events, nothing
stored. A wrong or partial answer on A whose text matches the answer key of an ask on B (and not
A's own key) is one sign of the mix-up; MIN_HITS of them make the pair. Short keys ("b", "12")
match by luck and are never read."""

from collections import Counter
from collections.abc import Iterable, Mapping

from keepfold import levels
from keepfold.answer_key import key_matches
from keepfold.events import norm_answer

MIN_HITS = 2  # wrong answers on A that gave B's key; one is a slip
MIN_KEY = 3  # characters of a normalised key worth matching

__all__ = ("confused_with", "contrast_hint")


def _keys(items) -> dict[str, set[str]]:
    """concept -> the answer keys asked on it, short keys left out."""
    keys: dict[str, set[str]] = {}
    for it in items:
        key = it.ev.get("answer_key")
        if isinstance(key, str) and len(norm_answer(key)) >= MIN_KEY:
            keys.setdefault(it.concept, set()).add(key)
    return keys


def _gave(keys, answer: str) -> bool:
    """Does the answer give one of `keys`? shortcut: the key's text must appear in the answer,
    so an equivalent form (2x+2 for 2(x+1)) is not read."""
    na = norm_answer(answer)
    return any(norm_answer(k) in na and key_matches(k, answer) for k in keys)


def _siblings(it, keys) -> list[str]:
    """The other concepts whose key this wrong answer gives, none when it gave its own."""
    answer = it.ev.get("learner_answer")
    if it.verdict not in ("wrong", "partial") or not isinstance(answer, str):
        return []
    if _gave(keys.get(it.concept, ()), answer):
        return []
    return [c for c, ks in keys.items() if c != it.concept and _gave(ks, answer)]


def confused_with(
    events: Iterable[dict], problem_concepts: Mapping[str, str | list[str]] | None = None
) -> dict[str, list[tuple[str, int]]]:
    """concept A -> [(concept B, hits)], most hits first, for every pair with >= MIN_HITS."""
    items = [it for it in levels._items(list(events), problem_concepts) if it.concept]
    keys = _keys(items)
    hits = Counter((it.concept, b) for it in items for b in _siblings(it, keys))
    out: dict[str, list[tuple[str, int]]] = {}
    for (a, b), n in sorted(hits.items(), key=lambda t: (-t[1], t[0])):
        if n >= MIN_HITS:
            out.setdefault(a, []).append((b, n))
    return out


def contrast_hint(title: str) -> str:
    """The one line a plan item shows: untrusted titles are cut to one short line."""
    return f"Often mixed up with {' '.join(title.split())[:60]}: check what sets them apart."
