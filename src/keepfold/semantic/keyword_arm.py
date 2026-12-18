"""The BM25 arm and the phonetic BM25 arm of `recall`, and the query-term cover of a page.

Scores are scaled so the best hit is 1. `_phon_terms` is what lets "bharat" find a page written in
Devanagari."""

from __future__ import annotations

from keepfold import translit
from keepfold.index import PHON_SCRIPT, Index
from keepfold.textnorm import RUN_RE, WORD_RE, normalize_for_search

from . import query_words

__all__ = [
    "_is_roman",
    "_phon_terms",
    "_cover",
    "_keyword",
    "_phonetic",
    "_scaled",
    "_top_one",
]


# Roman Hindi and Urdu function words and verb forms that English and romanised Malayalam have
# none of. A Latin query word gets a consonant key only in a query with two of them: else an
# English question's unseen words (throws, entry) key-matched Urdu pages. The verb forms are there
# because `keepfold_recall` hands over the topic, less words like "ka", "hai" and "kitne"
# (query.py): "hailmet ka milega" must still count. No language pack holds these (ur.json's
# romanised stopwords are two words); kept here, not in translit, so the FOLDS stamp stays.
_HINDUSTANI = frozenset(
    """
hai hain tha thi hota hoti hote ka ki ke ko se mein aur nahi nahin kya kab kaun kaunsa kahan kaise
kyun kitna kitne kitni tak mera meri mere
aata aati aate milega milegi milenge hoga hogi honge karta karti karte karna karen karein batao
bataiye kijiye chahiye sakta sakti sakte raha rahi rahe gaya gayi gaye jata jati jate banate
banana lagta lagti
""".split()
)


def _is_roman(text: str) -> bool:
    """Whether `text` reads as Roman Urdu: two Hindustani function words (`_HINDUSTANI`)."""
    tokens = WORD_RE.findall(normalize_for_search((text or "").lower()))
    return len(_HINDUSTANI.intersection(tokens)) >= 2


def _phon_terms(index: Index, query: str, roman: bool | None = None) -> list[tuple[str, str]]:
    """The phonetic arm's terms: per skeleton of `_words`, its `phon` match and its `phw`
    match ("" for none). A word in script searches every phon column, and phw (the other Latin
    words' skeletons) exactly; a Latin word the Devanagari and Malayalam words'
    (index.PHON_SCRIPT), and the Latin names' and phw exactly only when the keyword arm finds
    no page for it ("biriyani" meets "biryani"), so English never counts twice. A skeleton
    under VARIANT_MIN letters never meets Latin words. A Devanagari word, and a Latin word of a
    query with two Hindustani function words (`_HINDUSTANI`), also meet an Urdu page by
    its consonant key, inside the same phon match (a Latin word's 3-letter key only when no page
    has the word). An Arabic-script word's keys meet a Hindi page's, in phw. shortcut: so with
    "biryani" and "biriyani" both in a vault, each finds only its own spelling by sound (the
    other by meaning); matching per page (phw rowid NOT IN the word's fts match) would, at the
    cost of English sound-alikes (card and cart, sleep and slip). `roman`: the gate, decided by
    the caller from the text the user typed (a parsed topic has lost its function words); None:
    decided from `query`."""
    out = []
    if roman is None:
        roman = _is_roman(query)
    for w in query_words._words(query):
        script = translit.INDIC.search(w)
        for s in WORD_RE.findall(translit.skeleton(w)):
            if RUN_RE.search(s):  # Han and Thai have no sound skeleton: the han columns cover them
                continue
            out.append(_phon_term(index, w, s, script, roman))
    return list(dict.fromkeys(out))


def _key(word: str, skeleton: str, script, roman: bool) -> str:
    """The consonant key a Devanagari word, or a Latin word of a Roman Urdu query (`roman`: two
    Hindustani function words), meets Urdu pages by ("" for any other)."""
    if script:
        return translit.cons_key(skeleton) if "\u0900" <= word[0] <= "\u097f" else ""
    return translit.latin_key(word) if roman and word.isascii() else ""


def _phw_match(word: str, skeleton: str, variant: bool) -> str:
    """The phw match of a word: its skeleton when it may meet Latin words, and an Arabic-script
    word's keys, which meet a Hindi page's."""
    terms = [f'"{skeleton}"'] if variant else []
    if translit.ARABIC_WORD.fullmatch(word):
        terms += [f'"{translit.KEY_MARK}{k}"' for k in translit.arabic_keys(word)]
    return " OR ".join(terms)


def _phon_term(index: Index, word: str, skeleton: str, script, roman: bool) -> tuple[str, str]:
    """The (phon match, phw match) of one skeleton `skeleton` of `word`; `script` is set for a
    word in Devanagari or Malayalam, `roman` for a Roman Urdu query. The consonant key
    (`translit.cons_key`) is ORed into the phon match, so it meets an Urdu page's key and adds no
    term of its own; an Arabic-script word's keys go into the phw match, where a Hindi page's
    are."""
    t = f"{'{names body latin}' if script else PHON_SCRIPT} : {query_words._quoted([skeleton])[0]}"
    key = _key(word, skeleton, script, roman)
    # whether the keyword arm has no page for the word: asked once, and only when it decides
    unseen = (
        not script
        and (len(skeleton) >= translit.VARIANT_MIN or len(key) == translit.KEY_MIN)
        and not index.fts_any(" OR ".join(query_words._quoted([word])))
    )
    variant = len(skeleton) >= translit.VARIANT_MIN and (script or unseen)
    terms = [t]
    if variant and not script:
        terms.append(f'latin : "{skeleton}"')
    if len(key) >= translit.KEY_SURE or len(key) == translit.KEY_MIN and unseen:
        terms.append(f'{PHON_SCRIPT} : "{translit.KEY_MARK}{key}"')
    return f"({' OR '.join(terms)})", _phw_match(word, skeleton, variant)


def _cover(
    index: Index, query: str, phon: bool = False, roman: bool | None = None
) -> dict[str, float]:
    """Page id -> share of the query's terms it matches (pages matching none are absent);
    `phon`: of its phonetic terms, in the phonetic arm; `roman` as in `_phon_terms`."""

    def ids(table: str, match: str) -> set[str]:
        if not match:
            return set()
        if table == "phw":
            return set(index.phw_match(match))
        if table == "fts":
            return set(index.fts_ids(match))
        return {i for i, _ in index.phon_match(match)}

    hits = (
        [ids("phon", p) | ids("phw", w) for p, w in _phon_terms(index, query, roman)]
        if phon
        else [ids("fts", t) for t in query_words._terms(query)]
    )
    n: dict[str, int] = {}
    for h in hits:
        for i in h:
            n[i] = n.get(i, 0) + 1
    return {i: c / len(hits) for i, c in n.items()}


def _keyword(index: Index, query: str) -> dict[str, float]:
    """BM25 over the FTS index, any non-stopword term (OR), scaled so the best hit is 1. The last
    query's scores are kept per index generation: the anchor (anchor.serve) asks again for the
    query the search just ranked, and a common word's posting list costs ~70 ms at 10k pages.
    Callers only read the dict."""
    slot = index.memo("keyword_last", lambda: [None])
    hit = slot[0]
    if hit is None or hit[0] != query:
        hit = slot[0] = (query, _scaled(index, query_words._terms(query)))
    return hit[1]


def _phonetic(index: Index, query: str, roman: bool | None = None) -> dict[str, float]:
    """The phonetic arm: `_keyword` over the phonetic shadow (index.PHON_BM25), so "bharat" finds
    "भारत" and "भारत" finds a page named "Bharat". For transliterated names: a page meets each
    skeleton once,
    by phon or else by its Latin words (phw, index.PHW_BM25), so a name a page has in its title
    and body does not count twice. (Summing each term's BM25 is the ORed query's BM25.)
    `roman` as in `_phon_terms`."""
    s: dict[str, float] = {}
    for p, w in _phon_terms(index, query, roman):
        hit = dict(index.phon_match(p))
        for i, b in index.phw(w) if w else ():
            hit.setdefault(i, b)
        for i, b in hit.items():
            s[i] = s.get(i, 0.0) - b
    return _top_one(s)


def _scaled(index: Index, terms: list[str]) -> dict[str, float]:
    if not terms:
        return {}
    got = index.fts_scores(f"({' OR '.join(terms)})")
    top = max((-b for _, b in got), default=0.0)  # _top_one, in one pass
    return {i: -b / top for i, b in got} if top > 0 else {}


def _top_one(s: dict[str, float]) -> dict[str, float]:
    top = max(s.values(), default=0.0)
    return {i: v / top for i, v in s.items()} if top > 0 else {}
