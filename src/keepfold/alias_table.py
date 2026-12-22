"""Alias table: short, romanised and shorthand words ("dp", "dukaan") to the pages they name.

Built per index generation from the pages' exact normalised keys (titles, ids, `aliases:`, the
catalog's aliases, a Latin reading of a script title, the initials of a multi-word title).
Pages join one class (a union-find) only through an equal title, id or alias key or an identical
body, never through a fuzzy or cosine edge. One pass over a prompt (`expanded`) finds the longest
exact phrases in a trie of the keys and appends the title of each class's cheapest member to the
query for ranking. A cache in memory; nothing is written to a note or to the vault.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property

from keepfold import translit
from keepfold.index import STOPWORDS, aliases
from keepfold.textnorm import normalize_for_search

MAX_TITLES = 3  # titles appended to one query
MAX_CLASS = 10  # a class of more titles holds unrelated pages: it is dropped
MAX_CLASSES_PER_KEY = 6  # a key of more classes ("api") is too common to name one page
COMMON_SHARE = 0.03  # a one-word key in this share of the pages' bodies ("map", "like") names none
COMMON_MIN = 10  # ...of at least this many pages
_WORD = re.compile(r"\w+", re.UNICODE)
_END = "\0"  # the trie key that marks a finished phrase


def _words(text: str) -> list[str]:
    return _WORD.findall(normalize_for_search(str(text)).casefold())


def _script(text: str) -> bool:
    """Does the text hold a letter outside ASCII (Devanagari, Malayalam...)?"""
    return not text.isascii()


@dataclass
class AliasTable:
    parent: dict[str, str] = field(default_factory=dict)  # union-find over page ids
    title: dict[str, str] = field(default_factory=dict)
    keys: dict[str, set[str]] = field(default_factory=dict)  # phrase -> page ids
    trie: dict = field(default_factory=dict)
    common: frozenset = frozenset()  # words too common in the bodies to be a one-word key

    def find(self, i: str) -> str:
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a: str, b: str) -> None:
        self.parent[self.find(a)] = self.find(b)

    @cached_property
    def classes(self) -> dict[str, list[str]]:
        """Class root -> members; read after the build is done."""
        out: dict[str, list[str]] = {}
        for i in self.parent:
            out.setdefault(self.find(i), []).append(i)
        return out

    def largest(self) -> int:
        """The most titles any class holds (`MAX_CLASS` caps what is served)."""
        return max((len(m) for m in self.classes.values()), default=0)

    def _add_phrase(self, phrase: str, page: str, union: bool) -> None:
        words = _words(phrase)
        if not words or len(" ".join(words)) < 2:
            return
        if all(w in STOPWORDS or (len(words) == 1 and w in self.common) for w in words):
            return
        key = " ".join(words)
        pages = self.keys.setdefault(key, set())
        if union:
            for other in pages:
                self.union(other, page)
        pages.add(page)
        node = self.trie
        for w in words:
            node = node.setdefault(w, {})
        node[_END] = key

    def phrases_in(self, text: str) -> list[str]:
        """The longest exact phrases of the keys in `text`, left to right, none overlapping."""
        words, out, i = _words(text), [], 0
        while i < len(words):
            node, best, j = self.trie, None, i
            while j < len(words) and (node := node.get(words[j])) is not None:
                j += 1
                if _END in node:
                    best = (j, node[_END])
            if best:
                out.append(best[1])
                i = best[0]
            else:
                i += 1
        return out

    def titles_for(self, query: str) -> list[str]:
        """Up to MAX_TITLES titles (longest phrase first) for the classes the query names."""
        members = self.classes
        wants_script = _script(query)
        out, seen = [], set()
        for phrase in sorted(self.phrases_in(query), key=lambda p: -len(p)):
            roots = {self.find(i) for i in self.keys[phrase]}
            roots = {r for r in roots if len(members[r]) <= MAX_CLASS}
            if len(roots) > MAX_CLASSES_PER_KEY:
                continue
            for root in sorted(roots):
                best = min(
                    members[root],
                    key=lambda i: (_script(self.title[i]) != wants_script, len(self.title[i]), i),
                )
                if set(phrase.split()) <= set(_words(self.title[best])):
                    continue  # the title's own words are in the query: the keyword arm has them
                if root not in seen and len(out) < MAX_TITLES:
                    seen.add(root)
                    out.append(self.title[best])
        return out


def _skipped(n: dict) -> bool:
    """A page that never enters the table: a topic hub, an empty concept or a chat."""
    from keepfold import pending
    from keepfold.semantic.page_weights import is_chat
    from keepfold.topics.hub_tree import is_hub

    if is_hub(n) or is_chat(n):
        return True
    return n["kind"] == "concept" and pending.bare(n["title"], n["fields"], n["body"])


def _body_hash(body: str) -> str | None:
    text = " ".join(_words(body))
    return hashlib.sha1(text.encode()).hexdigest() if len(text) >= 40 else None


def _page_keys(i: str, n: dict, catalog) -> tuple[list[str], list[str]]:
    """(keys that join classes, lookup-only keys) of one page."""
    title = str(n["title"])
    entry = catalog.entries.get(i) if catalog is not None else None
    joining = [title, i.replace("-", " "), *aliases(n["fields"]), *(entry.aliases if entry else [])]
    lookup = []
    if _script(title):
        lookup.append(translit.to_latin(title))
    initials = "".join(w[0] for w in _words(title))
    if 2 <= len(_words(title)) <= 5:
        lookup.append(initials)
    return joining, lookup


def _common_words(index) -> frozenset[str]:
    """The words that are in more than COMMON_SHARE of the pages' bodies."""
    seen, pages = Counter(), 0
    for _, n in index.iter_notes():
        pages += 1
        seen.update(set(_words(n["body"])))
    cut = max(COMMON_MIN, COMMON_SHARE * pages)
    return frozenset(w for w, c in seen.items() if c > cut)


def build(index) -> AliasTable:
    table = AliasTable(common=_common_words(index))
    private = index._private
    by_body: dict[str, str] = {}
    for i, n in index.iter_notes():
        if i in private or _skipped(n):
            continue
        table.parent[i], table.title[i] = i, str(n["title"])
        joining, lookup = _page_keys(i, n, index.catalog)
        for phrase in joining:
            table._add_phrase(phrase, i, union=True)
        for phrase in lookup:
            table._add_phrase(phrase, i, union=False)
        if (h := _body_hash(n["body"])) is not None:
            if h in by_body:
                table.union(by_body[h], i)
            by_body.setdefault(h, i)
    table.classes  # noqa: B018  (the first read folds the classes: do it in the build)
    return table


def table_of(index) -> AliasTable:
    return index.memo("alias_table", lambda: build(index))


def expanded(index, query: str) -> str:
    """`query` with the titles its shorthand names appended (unchanged when it names none)."""
    titles = table_of(index).titles_for(query)
    return f"{query} {' '.join(titles)}" if titles else query
