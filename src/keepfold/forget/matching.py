"""Which texts a forget sweeps and the patterns that find them. A free text is swept only when it
is specific (MIN_CHAT characters, or MIN_TEXT and two words); a person's name from MIN_TEXT;
name phrases ("Farah Siddiqui", "Hunter 350") of the forgotten text everywhere, however short.
Word edges count the combining marks of Indic scripts as word characters. Pure functions: no
files, no vault."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator

from keepfold.vault import Vault

__all__ = (
    "MIN_TEXT",
    "MIN_CHAT",
    "_texts",
    "CALENDAR",
    "TITLES",
    "EDGE",
    "_known",
    "_seen",
    "_phrases",
    "WORD",
    "CJK",
    "_edge",
    "_pattern",
    "_needles",
)


MIN_TEXT, MIN_CHAT = 4, 12  # characters; a page title like "Math" is never swept from chats


def _texts(texts, names=(), more=(), known=()) -> tuple[set[str], set[str]]:
    """(texts swept from Keepfold's own files, from chats). A free text is swept only when it is
    specific: MIN_CHAT characters, or MIN_TEXT and two words or more ("Python" alone would
    hit years of chats); from chats, MIN_CHAT. A person's name (`names`) is swept everywhere
    from MIN_TEXT, one word too: forgetting a person means every mention of them. The name
    phrases (`_phrases`) of `texts` and of `more` (a forgotten page's body: no bare pairs, as
    its other names are forgotten only in its own words) are swept from both, however short:
    a chat says "Hunter 350" where the forgotten line said "Royal Enfield Hunter 350". The names
    `known` (`_known`) that `texts` or `more` hold in any case or script are swept too (`_seen`)."""

    def norm(t):
        return " ".join(str(t).split())

    names = {n for n in map(norm, names) if len(n) >= MIN_TEXT}
    own = {t for t in map(norm, texts) if len(t) >= MIN_CHAT or (len(t) >= MIN_TEXT and " " in t)}
    found = (
        {p for t in texts for p in _phrases(str(t))}
        | {p for t in more for p in _phrases(str(t), pairs=False)}
        | _seen([*texts, *more], known)
    )
    return own | names | found, {t for t in own if len(t) >= MIN_CHAT} | names | found


# a capitalized word is a name, but a month or a weekday ("in October 2026" is no name)
CALENDAR = frozenset(
    "january february march april may june july august september october "
    "november december monday tuesday wednesday thursday friday saturday "
    "sunday".split()
)
TITLES = frozenset({"dr", "mr", "mrs", "ms", "prof", "st"})  # "Dr. Farah": no sentence end
EDGE = "\"'“”‘’()[]{}<>,;:.!?*_`"


def _known(vault: Vault) -> set[str]:
    """The names Keepfold already knows: every people page's title and aliases (whitespace
    normalized) that is two words or more, or a caseless-script word (a lone Latin word is no
    name here: "Ramesh" is another chat's Ramesh too)."""
    from keepfold.index import aliases

    out = set()
    for n in vault.iter_notes("person"):
        for name in (str(n.fields.get("title") or ""), *aliases(n.fields)):
            name = " ".join(str(name).split())
            if len(name) >= 2 and (" " in name or CJK.search(name)):
                out.add(name)
    return out


def _seen(texts: Iterable[object], known: Iterable[str]) -> set[str]:
    """The names in `known` that `texts` hold whole, in any case or script: a chat that wrote
    "ramesh bhaiya" or "रमेश शर्मा" names the same person as the page that says so. Capitalised
    names are `_phrases`'s; these are the ones it cannot see."""
    flat = [" ".join(str(t).split()).casefold() for t in texts]
    return {
        n
        for n in known
        if any(n.casefold() in t for t in flat)
        and (pat := _pattern([n])) is not None  # never None: `n` is one phrase
        and any(re.search(pat.pattern, t, re.IGNORECASE) for t in flat)
    }


def _classify(core: str, first: bool, stopwords) -> tuple[str, str, bool]:
    """(word, "name" | "num" | "", is a stopword) for a token stripped of its edge marks. A name
    is capitalized, not first in its sentence, not a stopword, month or weekday."""
    low = core.casefold()
    if any(c.isdigit() for c in core):
        kind = "num"
    elif (
        core[0].isupper()
        and not first
        and len(core) > 1
        and low not in stopwords
        and low not in CALENDAR
    ):
        kind = "name"
    else:
        kind = ""
    return core, kind, low in stopwords


def _clauses(line: str, stopwords) -> list[list[tuple[str, str, bool]]]:
    """A line cut into clauses at its punctuation, each a list of `_classify`'d words."""
    words, first = [], True  # first: the next word starts a sentence
    clauses = [words]
    for tok in line.split():
        core = tok.strip(EDGE)
        if tok[0] in EDGE and words:
            clauses.append(words := [])
        if re.search(r"\w", core):  # not a bullet or a heading's marks
            words.append(_classify(core, first, stopwords))
            first = False
        if tok[-1] in ".!?" and core.casefold() not in TITLES:
            first = True
        if tok[-1] in EDGE and words:
            clauses.append(words := [])
    return clauses


def _name_runs(ws: list[tuple[str, str, bool]], pairs: bool) -> Iterator[list]:
    """The runs of 2 to 4 words (3 or 4 without `pairs`) of one clause that hold a name word, not
    a title like Dr alone."""
    names = [k == "name" and w.casefold() not in TITLES for w, k, _ in ws]
    for n in (2, 3, 4)[not pairs :]:
        for i in range(len(ws) - n + 1):
            if any(names[i : i + n]):
                yield ws[i : i + n]


def _is_phrase(run: list[tuple[str, str, bool]]) -> bool:
    """Is a run that holds a name a phrase: two words only when both are names or numbers, three
    or four when two of them are not stopwords?"""
    if len(run) == 2:
        return all(k for _, k, _ in run)
    return sum(not s for _, _, s in run) >= 2


def _phrases(text: str, pairs: bool = True) -> set[str]:
    """The name phrases of a forgotten text: each run of 2 to 4 words inside one clause that
    holds a name word (capitalized but not first in its sentence, not a stopword, month,
    weekday or a title like Dr alone): two words only when both are names or numbers ("Farah
    Siddiqui", "Hunter 350"), three or four when two of them are not stopwords ("key Ramesh
    bhaiya"). A lone word never ("Ramesh", "Pune": another chat's Ramesh is someone else), nor
    a run of small words around one ("in the US"), so a chat keeps what does not carry the
    forgotten thing. Every phrase of a long page is kept: a name late in it is swept too."""
    from keepfold.index import STOPWORDS

    out: list[str] = []
    for line in text.splitlines():
        for ws in _clauses(line, STOPWORDS):
            out += [" ".join(w for w, _, _ in r) for r in _name_runs(ws, pairs) if _is_phrase(r)]
    return set(out)


# a word character: \w, the hyphen and the combining marks of Indic scripts (Devanagari to
# Malayalam) and of Meitei Mayek (the ranges of `translit.INDIC`) that \w leaves out ("शर्मा" ends in
# a vowel sign); a name must not match inside a longer word
WORD = "[\\w\\-\u0300-\u036f\u0900-\u0dff\uaaeb-\uaaef\uaaf5\uaaf6\uabe3-\uabea\uabec\uabed]"
CJK = re.compile("[\u3040-\u30ff\u3400-\u9fff]")  # no spaces between words: no edge to check


def _edge(c: str) -> bool:
    """Whether a text starting or ending in `c` needs a word edge."""
    return bool(re.match(WORD, c)) and not CJK.match(c)


def _pattern(texts, refs=None, exact: bool = True) -> re.Pattern | None:
    """Each of `texts` whole (not inside a longer word or id), any case, any run of whitespace
    between its words; each page in `refs` ({`<folder>/<id>`: kind}) never as a substring, only
    in its link forms ([[id]], [[id|...]], [[id#...]], <folder>/<id>, and `<kind> <id>` as
    session notes name it) and, with `exact`, as a whole string, case as written."""
    # a name typed in NFC or NFD matches either way (the file keeps the form it had)
    forms = {f for t in texts if t for f in (unicodedata.normalize(n, t) for n in ("NFC", "NFD"))}
    alts = [
        (rf"(?<!{WORD})" if _edge(t[0]) else "")
        + r"\s+".join(map(re.escape, t.split(" ")))
        + (rf"(?!{WORD})" if _edge(t[-1]) else "")
        for t in sorted(forms, key=len, reverse=True)
    ]
    for ref, kind in (refs or {}).items():
        folder, _, pid = ref.rpartition("/")
        f, i, k = re.escape(folder), re.escape(pid), re.escape(kind)
        link = (
            rf"\[\[(?:{f}/)?{i}(?:[#|][^\]\n]*)?\]\]|(?<![\w.-]){f}/{i}(?:\.md)?(?![\w-])"
            rf"|(?<![\w-]){k} {i}(?![\w-])"
        )
        alts.append(f"(?-i:{link}" + (rf"|\A{i}\Z" if exact else "") + ")")
    return re.compile("|".join(alts), re.IGNORECASE) if alts else None


def _needles(
    texts: Iterable[str], refs: Iterable[str] = (), hashes: Iterable[str] = ()
) -> list[str] | None:
    """Casefolded words one of which every match holds as written in a file, so a file without
    any is skipped unread (JSON escapes only quotes, backslashes, control and, from some
    writers, non-ASCII characters); None (read every file) when a text has no such word."""
    out = [*(r.rpartition("/")[2] for r in refs), *hashes]
    for t in texts:
        w = max(t.split(), key=len)
        if not (w.isascii() and w.isprintable()) or '"' in w or "\\" in w:
            return None
        out.append(w)
    return [n.casefold() for n in out]
