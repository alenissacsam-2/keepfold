"""Alias table: short, romanised and shorthand words ("dukaan", initials) to the page they name.

Built per index generation from the pages' exact normalised keys: titles and ids (an equal one
joins a union-find class), `aliases:` and the catalog's aliases, a Latin reading of a script title
and the initials of a multi-word title (these only name a page, never join one: two pages that
share an alias are two classes, so the alias is ambiguous). Pages share a class only through an
equal title or id or an identical body, never through a fuzzy or cosine edge. A page's keys are
worked out once per (title, aliases) and kept, so a changed page costs its own keys, and bodies
are read only by the store's per-page folds. One pass over a prompt (`expanded`) finds the longest
exact phrases in a trie of the keys and appends the title of each class's cheapest member to the
query. A phrase adds a title only when it names exactly one class (ambiguity abstains), is not a
run inside another class's title, and is not one or two common words. An initials key needs a
query word of 2 to 5 letters that is not a common word. A cache in memory; nothing is written to
a note or to the vault.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property, lru_cache

from keepfold import pending, translit
from keepfold.index import STOPWORDS, aliases
from keepfold.textnorm import WORD_RE, normalize_for_search

MAX_TITLES = 3  # titles appended to one query
MAX_CLASS = 10  # a class of more titles holds unrelated pages: it is dropped
BROAD_KINDS = ("area", "domain")  # a page of these kinds is the dearest member of its class
COMMON_SHARE = 0.03  # a word in this share of the pages is common ("map", "like", "top")...
COMMON_MIN = 10  # ...of at least this many pages
_ACRONYM = re.compile(r"\b[A-Z]{2,}\b")
_INITIALS = re.compile(r"[a-z]{2,5}")
_END = "\0"  # the trie key that marks a finished phrase
ABBREVIATIONS_ON = (
    True  # X2.6 arm AL (docs/benchmarks/ideas-1.0.md); off: only the vault's own aliases
)
ABBREVIATIONS = {
    "dp": "dynamic programming डायनामिक प्रोग्रामिंग ഡൈനാമിക് പ്രോഗ്രാമിംഗ്",
    "os": "operating system ऑपरेटिंग सिस्टम ഓപ്പറേറ്റിംഗ് സിസ്റ്റം",
    "ml": "machine learning मशीन लर्निंग മെഷീൻ ലേണിംഗ്",
    "gd": "group discussion ग्रुप डिस्कशन ഗ്രൂപ്പ് ഡിസ്കഷൻ",
    "lcs": "longest common subsequence",
    "fyp": "final year project",
    "cv": "curriculum vitae resume रिज्यूमे റെസ്യൂമെ",
    "bfs": "breadth first search",
    "dfs": "depth first search",
    "dbms": "database management system",
    "oop": "object oriented programming",
    "cpu": "central processing unit",
    "tcp": "transmission control protocol",
    "dns": "domain name system",
    "sql": "structured query language",
    "lru": "least recently used",
    "api": "application programming interface",
    "ai": "artificial intelligence",
    "cnn": "convolutional neural network",
    "hr": "human resources",
}  # students' shorthand and its expansions in English, Hindi and Malayalam (machine-written)
_DEVANAGARI = re.compile("[\u0900-\u097f]")
_MALAYALAM = re.compile("[\u0d00-\u0d7f]")


def _words(text: str) -> list[str]:
    return WORD_RE.findall(normalize_for_search(str(text)).casefold())


def _script(text: str) -> bool:
    """Does the text hold a letter outside ASCII (Devanagari, Malayalam...)?"""
    return not text.isascii()


def _roman_hindi(query: str) -> bool:
    """Is the query Roman Hindi (two Hindustani function words, `keyword_arm._is_roman`)? Imported
    at the call: the semantic package imports this file."""
    from keepfold.semantic.keyword_arm import _is_roman

    return _is_roman(query)


def _expansion(abbreviation: str, query: str) -> str:
    """The English words of `abbreviation`'s expansion, and its Hindi ones only for a query that is
    in Hindi (Devanagari, or Roman Hindi), its Malayalam ones only for one in Malayalam script:
    Indic words appended to an English or Swahili query pulled unrelated pages above the gold."""
    hindi = bool(_DEVANAGARI.search(query)) or _roman_hindi(query)
    malayalam = bool(_MALAYALAM.search(query))
    return " ".join(
        w
        for w in ABBREVIATIONS[abbreviation].split()
        if w.isascii() or (hindi and _DEVANAGARI.match(w)) or (malayalam and _MALAYALAM.match(w))
    )


def _key(phrase: str) -> str | None:
    """The normalised words of `phrase` as one key; None for one too short or all stopwords."""
    words = _words(phrase)
    key = " ".join(words)
    return None if len(key) < 2 or all(w in STOPWORDS for w in words) else key


@lru_cache(maxsize=50_000)
def _keys_of(i: str, title: str, names: tuple[str, ...]) -> tuple:
    """(title and id keys, alias keys, Latin reading, initials, acronyms) of one page. Kept by
    content, so a page whose title and aliases did not change is not worked out again."""
    own = {k for p in (title, i.replace("-", " ")) if (k := _key(p))}
    named = {k for p in names if (k := _key(p))} - own
    latin = _key(translit.to_latin(title)) if _script(title) else None
    words = _words(title)
    initials = "".join(w[0] for w in words) if 2 <= len(words) <= 5 else None
    shout = {w.casefold() for p in (title, *names) for w in _ACRONYM.findall(p)}
    return tuple(sorted(own)), tuple(sorted(named)), latin, initials, frozenset(shout)


def _hindustani() -> frozenset[str]:
    """Roman Hindi function words (imported at the call: the semantic package imports this file)."""
    from keepfold.semantic.keyword_arm import _HINDUSTANI

    return _HINDUSTANI


def _bare_body(title: str, body: str) -> bool | None:
    """The body half of `pending.bare`, as a per-page fold (None: the page has a body)."""
    return True if pending.bare(title, {}, body) else None


def _body_hash(title: str, body: str) -> bytes | None:
    text = body.strip()
    return hashlib.sha1(text.encode()).digest() if len(text) >= 40 else None


@dataclass
class AliasTable:
    parent: dict[str, str] = field(default_factory=dict)  # union-find over page ids
    title: dict[str, str] = field(default_factory=dict)
    broad: set[str] = field(default_factory=set)  # ids of the area and domain pages
    runs: dict[str, str] = field(default_factory=dict)  # page id -> " its title words "
    keys: dict[str, set[str]] = field(default_factory=dict)  # title, id or alias key -> page ids
    latin: dict[str, set[str]] = field(default_factory=dict)  # Latin reading of a script title
    initials: dict[str, set[str]] = field(default_factory=dict)
    trie: dict = field(default_factory=dict)
    acronyms: set[str] = field(default_factory=set)  # words written in capitals in a title
    vocab: Callable = lambda terms: (0, {})  # `Index.vocab`: (pages, {word: pages that hold it})
    _df: dict[str, int] = field(default_factory=dict)
    _pages: int = 0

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

    def _add(self, tier: dict[str, set[str]], key: str | None, page: str, join: bool) -> None:
        if key is None:
            return
        pages = tier.setdefault(key, set())
        if join:
            for other in pages:
                self.union(other, page)
        pages.add(page)
        node = self.trie
        for w in key.split():
            node = node.setdefault(w, {})
        node[_END] = key

    def add_page(self, i: str, n: dict, names: tuple[str, ...]) -> None:
        """Enter one page (`n`: its row; `names`: its aliases) with its keys, from `_keys_of`."""
        title = str(n["title"])
        own, named, latin, initials, shout = _keys_of(i, title, names)
        self.parent[i], self.title[i] = i, title
        self.runs[i] = f" {' '.join(_words(title))} "
        if n["kind"] in BROAD_KINDS:
            self.broad.add(i)
        self.acronyms |= shout
        for key in own:
            self._add(self.keys, key, i, join=True)
        for key in named:
            self._add(self.keys, key, i, join=False)
        self._add(self.latin, latin, i, join=False)
        self._add(self.initials, initials, i, join=False)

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

    def _common(self, word: str) -> bool:
        """Is `word` one many pages hold, so that it names no page (a capital-written one is an
        acronym, never common)? A function word of English or of Roman Hindi ("ka", "hai") always
        is. The share comes from the index's word counts, asked per word once."""
        if word in STOPWORDS or word in _hindustani():
            return True
        if word in self.acronyms:
            return False
        if word not in self._df:
            self._pages, got = self.vocab([word])
            self._df[word] = got.get(word, 0)
        return self._df[word] > max(COMMON_MIN, COMMON_SHARE * self._pages)

    def _class_of(self, phrase: str) -> str | None:
        """The one class `phrase` names, or None to abstain. A tier of keys that were typed
        (title, id, alias) beats the Latin reading, which beats initials; the first tier that has
        the phrase decides, and a tier with more than one class abstains."""
        for tier in (self.keys, self.latin, self.initials):
            if pages := tier.get(phrase):
                break
        else:
            return None
        roots = {self.find(i) for i in pages}
        if len(roots) != 1 or len(self.classes[root := next(iter(roots))]) > MAX_CLASS:
            return None
        if tier is self.initials and not _INITIALS.fullmatch(phrase):
            return None
        words = phrase.split()
        if len(words) <= 2 and all(self._common(w) for w in words):
            return None
        needle = f" {phrase} "
        if any(needle in run and self.find(i) != root for i, run in self.runs.items()):
            return None  # a run inside another page's title ("top k" in "Heaps and top-k")
        return root

    def titles_for(self, query: str) -> list[str]:
        """Up to MAX_TITLES titles (longest phrase first) for the classes the query names."""
        wants_script = _script(query)
        out, seen = [], set()
        for phrase in sorted(self.phrases_in(query), key=lambda p: -len(p)):
            root = self._class_of(phrase)
            if root is None or root in seen or len(out) >= MAX_TITLES:
                continue
            best = min(
                self.classes[root],
                key=lambda i: (
                    i in self.broad,
                    _script(self.title[i]) != wants_script,
                    len(self.title[i]),
                    i,
                ),
            )
            if set(phrase.split()) <= set(_words(self.title[best])):
                continue  # the title's own words are in the query: the keyword arm has them
            seen.add(root)
            out.append(self.title[best])
        return out


def _skipped(index, i: str, n: dict, bare: dict) -> bool:
    """A page that never enters the table: a topic hub, an empty concept or a chat."""
    from keepfold.semantic.page_weights import _chat_page
    from keepfold.topics.hub_tree import is_hub

    if is_hub(n) or _chat_page(index, i, n):
        return True
    return n["kind"] == "concept" and i in bare and pending.bare(n["title"], n["fields"], "")


def _same_bodies(index, table: AliasTable, notes) -> list[list[str]]:
    """The ids of the table's pages that share one body (long enough to mean something), from
    the store's per-page hash folds of the kinds the table holds."""
    by_hash: dict[bytes, list[str]] = {}
    for kind in {notes[i]["kind"] for i in table.parent}:
        for i, h in index.folded(f"alias_body_{kind}", kind, _body_hash).items():
            if i in table.parent:
                by_hash.setdefault(h, []).append(i)
    return [ids for ids in by_hash.values() if len(ids) > 1]


def build(index) -> AliasTable:
    table = AliasTable(vocab=index.vocab)
    notes = index._notes
    bare = index.folded("alias_bare", "concept", _bare_body)
    catalog = index.catalog
    for i, n in notes.items():
        if _skipped(index, i, n, bare):
            continue
        entry = catalog.entries.get(i) if catalog is not None else None
        names = (*aliases(n["fields"]), *(entry.aliases if entry else ()))
        table.add_page(i, n, tuple(map(str, names)))
    for first, *rest in _same_bodies(index, table, notes):
        for other in rest:
            table.union(first, other)
    table.classes  # noqa: B018  (the first read folds the classes: do it in the build)
    return table


def table_of(index) -> AliasTable:
    return index.memo("alias_table", lambda: build(index))


def expanded(index, query: str) -> str:
    """`query` with the titles its shorthand names appended, then the expansions of the common
    abbreviations it holds, in the languages the query is in (unchanged when it names none)."""
    extra = list(table_of(index).titles_for(query))
    if ABBREVIATIONS_ON:
        extra += [_expansion(w, query) for w in dict.fromkeys(_words(query)) if w in ABBREVIATIONS]
    return f"{query} {' '.join(extra)}" if extra else query
