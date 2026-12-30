"""What a page becomes in the search index: the pure derivation functions `Index._add` and
`IndexStore` share. Nothing here touches a database or a file, so `FOLDS`, the hash of the
sources that decide these values, is a precise stamp: a change to any of them recomputes the
stored search columns from the stored raw text, and an edit anywhere else (index.py) does not.

The columns are the ones `Index` has always held: `search_cols` gives the seven text columns of
the `fts` table after the title and the kind (a page's normalized text and its Han bigrams),
`phonetic` the rows of `phon` and `phw` (translit.columns), `edges` the page's `edges` rows.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import secrets
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

from keepfold import translit, zawgyi
from keepfold.textnorm import MARKS, han_text, normalize_for_search
from keepfold.vault import HEADING_RE, ID_RE, Note

EDGE_KEYS = (
    "parent",
    "areas",
    "requires",
    "related",
    "mistakes",
    "concepts",
    "tests",
    "covers",
    "applies",
    "decisions",
    "project",
    "assessments",
    "application",
)
WIKILINK_RE = re.compile(r"^\[\[([^\]|#^]+)(?:[|#^][^\]]*)?\]\]$")
LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")  # a [[link]] anywhere in text
FENCE_RE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.MULTILINE | re.DOTALL)

# every script's combining marks (vowel signs, viramas, harakat: textnorm.MARKS) are
# word characters, not separators; remove_diacritics 2 still folds Latin accents (café -> cafe).
FTS_TOKENIZE = f"unicode61 remove_diacritics 2 tokenchars '{MARKS}'"
PHON_TOKENIZE = "unicode61 remove_diacritics 2"
PHW_TOKENIZE = "unicode61"
# the `fts` text columns after `id` and `kind`, in the order index.BM25 weighs them
FTS_COLUMNS = ("title", "aliases", "headings", "body", "hnames", "hbody", "summary")


def plain(v):
    """ruamel values to JSON-safe Python values."""
    if type(v) is str:  # most leaves, and every one of a snapshot's: skip the ABC checks
        return v
    if isinstance(v, Mapping):
        return {str(k): plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        return float(v)
    return str(v)


def target(raw) -> str | None:
    """'[[x]]', 'x', 'concept:x', '[[x|label]]', '[[x#heading]]' or '[[x^block]]' to the id
    'x'; None if it is not an id. The one link-target parser."""
    s = str(raw).strip()
    m = WIKILINK_RE.match(s)
    if m:
        s = m.group(1).strip()
    s = s.split(":", 1)[1] if ":" in s else s
    return s if ID_RE.fullmatch(s) else None


def link_targets(text: str) -> list[str]:
    """The ids of the [[links]] in `text`, in order, by `target`'s rules."""
    return [t for m in LINK_RE.finditer(text) if (t := target(f"[[{m.group(1)}]]"))]


def aliases(fields: Mapping) -> list[str]:
    """A page's `aliases:` (Obsidian's convention: a YAML list or one string), stripped, empty
    ones dropped. Untrusted note text, like a title."""
    a = fields.get("aliases") or []
    return [
        s
        for x in (a if isinstance(a, (list, tuple)) else [a])
        if x is not None and (s := str(x).strip())
    ]


def edge_targets(value) -> list[str]:
    items = (
        value.keys()
        if isinstance(value, Mapping)
        else value
        if isinstance(value, (list, tuple))
        else [value]
    )
    return [t for t in (target(x) for x in items if x is not None) if t]


def headings(body: str) -> list[str]:
    return [
        m.group(2)
        for line in body.splitlines()
        if line[:1] == "#" and (m := HEADING_RE.match(line))
    ]


def title_of(fields: Mapping, heads: list[str], id: str) -> str:
    return str(fields.get("title") or (heads[0] if heads else id))


def search_cols(names: tuple[str, str, str], heads: list[str], body: str) -> tuple[list[str], str]:
    """(the seven search columns of `FTS_COLUMNS`, `rest`): `names` are the title, the aliases
    joined and the summary. `rest` is what `phonetic` folds with the names."""
    cols, rest = _columns(names, heads, body)
    # A note with an unspaced-script run (the Han columns hold it) may be Burmese in Zawgyi: judged
    # once, as a whole, and indexed as the Unicode it means. The note file keeps what the learner
    # wrote and normalize_for_search stays a pure per-string fold; other text pays nothing here.
    if (cols[4] or cols[5]) and zawgyi.is_zawgyi(f"{names[0]} {names[1]} {names[2]} {body}"):
        names = tuple(map(zawgyi.to_unicode, names))
        return _columns(names, [*map(zawgyi.to_unicode, heads)], zawgyi.to_unicode(body))
    return cols, rest


def _columns(names: tuple[str, str, str], heads: list[str], body: str) -> tuple[list[str], str]:
    """`search_cols` of the text as it is."""
    cols = [*map(normalize_for_search, (*names[:2], " ".join(heads), body))]
    summ = normalize_for_search(names[2])
    rest = f"{cols[2]} {summ} {cols[3]}"
    cols += [han_text(f"{cols[0]} {cols[1]}"), han_text(rest), summ]
    return cols, rest


def phonetic(cols: list[str], rest: str, assamese: bool = False) -> tuple[list[str], str]:
    """([phon names, body, latin], the `phw` words) of a page whose search columns are `cols`;
    `assamese`: it holds ৰ or ৱ, so its Bengali-script words read as Assamese."""
    *phon, words = translit.columns(f"{cols[0]} {cols[1]}", rest, assamese)
    return phon, words


def edges(note: Note) -> list[tuple[str, str]]:
    """The (dst, type) edges of a page, sorted. Body [[links]] are `mentions` edges for every
    kind (RETR-6). Journals keep their old rule exactly; other kinds skip code fences and
    targets a frontmatter edge already has."""
    f = note.fields
    out = {(t, key) for key in EDGE_KEYS if f.get(key) is not None for t in edge_targets(f[key])}
    journal, body = note.kind == "journal", note.body
    if not journal and "[[" in body and ("```" in body or "~~~" in body):  # else a no-op
        body = FENCE_RE.sub("", body)
    typed = set() if journal else {t for t, _ in out}
    out |= {(t, "mentions") for t in link_targets(body) if t not in typed}
    return sorted(out)


class Derived(NamedTuple):
    """`cols`: the seven search columns; `raw`: the page's title, aliases, headings and summary
    as written (what `cols` come from). `parent`, `domain`: the frontmatter's, else the catalog
    entry's when `derive` was given one."""

    raw: tuple[str, str, str, str]
    cols: list[str]
    phon: list[str]
    words: str
    edges: list[tuple[str, str]]
    parent: str | None
    domain: str


def derive(note: Note, catalog_entry: Any = None) -> Derived:
    f, heads = note.fields, headings(note.body)
    title = title_of(f, heads, note.id)
    parent = (
        (edge_targets(f["parent"]) or [None])[0]
        if f.get("parent")
        else (catalog_entry.parent if catalog_entry else None)
    )
    domain = str(f.get("domain") or (catalog_entry.domain if catalog_entry else "") or "")
    names = (title, " ".join(aliases(f)), str(f.get("summary") or ""))
    # a chat turn's relative dates ("next Tuesday") also search as the days they meant: in the
    # derived columns only, never in the page. Imported here: `keepfold mcp` loads this module
    # before its `initialize` reply, which must not load the date rules (tests/test_budgets.py)
    from keepfold import reldates

    # a track's `subject` is frontmatter, not body: it searches with the body's words too
    extra = "\n".join(
        x
        for x in (reldates.tail(note.body), str(f.get("subject") or "") * (note.kind == "track"))
        if x
    )
    cols, rest = search_cols(names, heads, f"{note.body}\n{extra}" if extra else note.body)
    phon, words = phonetic(cols, rest, translit.assamese(title, names[1], names[2], note.body))
    return Derived(
        (title, names[1], " ".join(heads), names[2]), cols, phon, words, edges(note), parent, domain
    )


def _folds() -> str:
    """A hash of the sources that decide `derive`: this module, dates, reldates, textnorm,
    translit, loanwords, langpack (its code), zawgyi and its assets, the Han table and the index
    fields of every language pack. Random when one cannot be read, so such a build never trusts
    its rows."""
    from keepfold import langpack, loanwords, textnorm

    h = hashlib.sha256()
    try:
        here = Path(__file__)  # dates and reldates by path: FOLDS runs at import (test_budgets)
        for f in (
            here,
            here.with_name("dates.py"),
            here.with_name("reldates.py"),
            textnorm.__file__,
            translit.__file__,
            loanwords.__file__,
            langpack.__file__,
            Path(textnorm.__file__).parent / "assets" / "han_t2s.txt",
            zawgyi.__file__,
            Path(zawgyi.__file__).parent / "assets" / "zawgyi_model.dat",
            Path(zawgyi.__file__).parent / "assets" / "zawgyi_z2u.json",
        ):
            h.update(Path(f).read_bytes())
        packs = json.dumps(langpack.index_fields(), sort_keys=True, ensure_ascii=False)
        h.update(packs.encode("utf-8"))
    except OSError, TypeError, langpack.PackError:
        return secrets.token_hex(8)
    return h.hexdigest()[:16]


FOLDS = _folds()
# bump this when a change to `derive` or the folds stops indexing some text (a privacy
# fix). A change to FOLDS alone re-derives in batches while the old tables serve (index_store);
# a change to this stamp re-derives first, in one transaction, so the old text is never served.
FOLDS_BLOCKING = "1"
