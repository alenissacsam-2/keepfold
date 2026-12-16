"""The regex that finds phrases in a page's front matter, as JSON text, without parsing it.

Forget asks `IndexStore.mentioning` for the pages that may name a phrase; the full-text index
answers for the body and title, and this pattern answers for every other front-matter field.
The pattern may match more rows than the caller's own check does, never fewer.
"""

from __future__ import annotations

import re

NEEDLE_MAX = 60  # characters of a phrase the pattern looks for
FIELD_WS = re.compile(r"(?:\s|\\[nrt])+")  # a run of space, or JSON's escape of one
# as forget's `_edge`: no edge on CJK, which has no spaces between words (a looser needle than the
# caller's pattern is fine; a stricter one would lose a row)
_EDGE = re.compile(r"(?![\u3040-\u30ff\u3400-\u9fff])[\w-]")
_WORD_END = r"(?![\w-])"


def field_text(fields: str) -> str:
    """A row's `fields` JSON as the pattern reads it: casefolded, one space for each run."""
    return FIELD_WS.sub(" ", fields.casefold())


def _needle(phrase: str) -> tuple[str, str] | None:
    """(text to find, the lookahead its end needs: "" for none) for `phrase`, or None when it has
    no needle at all (then every row is a candidate). A phrase JSON writes another way (a quote,
    a backslash or a control character) is found by its longest word that has none."""
    norm = " ".join(phrase.casefold().split())
    if not norm:
        return None
    if not (norm.isprintable() and '"' not in norm and "\\" not in norm):
        ok = [w for w in norm.split() if '"' not in w and "\\" not in w and w.isprintable()]
        if not ok:
            return None
        norm = max(ok, key=len)
    cut = norm[:NEEDLE_MAX]
    end = _WORD_END if len(cut) == len(norm) and _EDGE.match(cut[-1]) else ""
    return cut, end


def _needle_words(phrases: list[str]) -> dict[str, str] | None:
    """needle -> its end lookahead for every phrase; None when one of them has no needle."""
    words: dict[str, str] = {}
    for phrase in phrases:
        needle = _needle(phrase)
        if needle is None:
            return None
        cut, end = needle
        words[cut] = end if words.get(cut, end) == end else ""
    return words


def _trie_node(needles: dict[str, str]) -> dict:
    """The needles as a nested dict of characters; a `None` key marks where one ends."""
    root: dict = {}
    for word, end in needles.items():
        node = root
        for ch in word:
            node = node.setdefault(ch, {})
        node[None] = end
    return root


def _trie_regex(node: dict) -> str:
    alts = [re.escape(ch) + _trie_regex(sub) for ch, sub in node.items() if ch is not None]
    if None in node:
        if not alts and not node[None]:
            return ""
        alts.append(node[None])  # one that ends here, whatever goes on past it
    return alts[0] if len(alts) == 1 else "(?:" + "|".join(alts) + ")"


def field_needles(phrases: list[str]) -> re.Pattern:
    """A pattern that finds any of `phrases` in a row's `fields` JSON as `field_text` makes it:
    each phrase whole (casefolded, one space between words, its first NEEDLE_MAX characters).
    A needle that starts or ends in a word character must not touch another, as the caller's own
    pattern has it (id `page-1` is not in `page-12`). One regex trie, so a row costs a few
    microseconds however many phrases (a forget of 100 pages sweeps ~900). A phrase with no
    needle at all makes every row a candidate; no phrase, no row."""
    words = _needle_words(phrases)
    if words is None:
        return re.compile("")
    left = {w: e for w, e in words.items() if _EDGE.match(w[0])}
    rest = {w: e for w, e in words.items() if w not in left}
    alts = []
    if left:
        alts.append(r"(?<![\w-])" + _trie_regex(_trie_node(left)))
    if rest:
        alts.append(_trie_regex(_trie_node(rest)))
    return re.compile("|".join(f"(?:{a})" for a in alts) or "(?!)")
