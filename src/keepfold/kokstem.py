"""Konkani case endings: find a word's stem, for a keyword query.

Konkani writes its case endings on the noun (`लग्नाक` to the wedding, `गांवांत` in the village,
`मेसाची` of the mess) and its infinitive takes the gender endings (`शिवपाचो`, `शिवपाचें`), so a
note with `लग्न` is not found by `लग्नाक`. `terms` gives each word of a query that
`langpack.engaged` reads as Konkani (it holds a marker of the `kok` pack) a group of FTS terms,
as `idaffix.terms` does for Indonesian: the word, and its stem, which FTS matches as a prefix
(`शिवप`* meets `शिवपाचो`). Every other query is quoted as it was.

shortcut: a short list of the common endings, not a morphology: a word that takes another is
quoted whole; add the ending to SUFFIXES.
"""

from __future__ import annotations

from collections.abc import Callable

# longest first; a stem keeps STEM_MIN letters (a 3-letter stem is no prefix term, see
# query_words._quoted), so `अंत` (end) and `घरांत` are not cut
SUFFIXES = ("ाचें", "ाचो", "ाची", "ाचे", "ांत", "ाक", "ेक", "ार", "ान", "ंत")
STEM_MIN = 4


def stem(word: str) -> str:
    """`word` less its longest ending, or `word` when it has none or the rest would be too short."""
    for suffix in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= STEM_MIN:
            return word[: -len(suffix)]
    return word


def quoting(quote: Callable[[list[str]], list[str]]) -> Callable[[list[str]], list[str]]:
    """`quote` (words to FTS terms) with each word that has a stem ORed with it as one group, so
    a word still counts as one term for the query-term cover."""

    def stemmed(words: list[str]) -> list[str]:
        out = []
        for word in words:
            base = quote([word])
            group = list(dict.fromkeys(base + quote([stem(word)])))
            out += [f"({' OR '.join(group)})"] if len(group) > len(base) else base
        return list(dict.fromkeys(out))

    return stemmed
