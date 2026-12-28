"""The BM25 arm and the phonetic BM25 arm of `recall`, and the query-term cover of a page.

Scores are scaled so the best hit is 1. `_phon_terms` is what lets "bharat" find a page written in
Devanagari."""

from __future__ import annotations

from collections.abc import Mapping

from keepfold import translit
from keepfold.index import PHON_SCRIPT, Index
from keepfold.textnorm import RUN_RE, WORD_RE, normalize_for_search

from . import query_words

__all__ = [
    "_is_roman",
    "_marks",
    "_phon_terms",
    "_cover",
    "term_sets",
    "pair_pages",
    "_keyword",
    "_phonetic",
    "_scaled",
    "_top_one",
    "phonetic_ids",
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


# Finglish (Persian in Latin letters) and Arabizi (Arabic in Latin letters and digits) function
# words, the same gate as `_HINDUSTANI`: a Latin word of a query with two words of one list meets
# Persian and Arabic pages by its consonant key. Only words that none of the Latin languages the
# bench holds (English, Roman Hindi and Urdu, Indonesian, Swahili, Tagalog, Vietnamese without
# tones) use. Left out, and who uses them: va, ba, chi (Vietnamese), ke, ro, chand, bas (Hindi),
# dar (Swahili: Dar es Salaam), ana (Swahili), bayad (Tagalog), di (Indonesian), fi, mesh, eh
# (English), enti (Roman Telugu).
_FINGLISH = frozenset("az baraye chera chetor hamin hast inja kheili kojast mikham nist".split())
_ARABIZI_WORDS = frozenset(
    """3ala 3lshan 3shan ahna emta enta ezay ezzay feen howa keda kaman leh lessa ma3lesh msh
ya3ni""".split()
)


# The gate, `_marks`: a string of the key marks a query's words may meet. `ARABIC_SCRIPT` is no key
# mark: it lets the Arabic-script words of a query that has no Urdu-only letter (an Urdu query
# has one in nearly every sentence: ہے, کے, ٹ) meet Persian, Arabic and Arabizi pages' keys.
ARABIC_SCRIPT = "a"


def _tokens(text: str) -> set[str]:
    return set(WORD_RE.findall(normalize_for_search((text or "").lower())))


def _is_roman(text: str) -> bool:
    """Whether `text` reads as Roman Urdu: two Hindustani function words (`_HINDUSTANI`)."""
    return len(_HINDUSTANI.intersection(_tokens(text))) >= 2


def _marks(text: str, loose: bool = False) -> str:
    """The gate of a query: `KEY_MARK` when its Latin words may meet Urdu keys (Roman Urdu: two
    Hindustani function words, or one with `loose`, for a short typed search; or a word of
    Urdu's own, `query_words.roman_urdu`), `ARABIC_MARK`
    when they may meet Persian and Arabic keys (Finglish or Arabizi: two function words of one
    list), `ARABIC_SCRIPT` when its Arabic-script words
    may meet an Arabizi page's keys (it holds such a word and no Urdu-only letter)."""
    text = normalize_for_search((text or "").lower())
    tokens = set(WORD_RE.findall(text))
    roman = len(_HINDUSTANI & tokens) >= (1 if loose else 2) or query_words.roman_urdu(tokens)
    # one typed Latin word may be Hindustani too (its 3-letter key still needs a word no page has)
    roman = roman or len(tokens) == 1 and text.isascii()
    marks = translit.KEY_MARK if roman else ""
    if len(_FINGLISH & tokens) >= 2 or len(_ARABIZI_WORDS & tokens) >= 2:
        marks += translit.ARABIC_MARK
    if not text.isascii() and translit.ARABIC_WORD.search(text) and not translit.URDU.search(text):
        marks += ARABIC_SCRIPT
    return marks


def _phon_terms(index: Index, query: str, marks: str | None = None) -> list[tuple[str, str]]:
    """The phonetic arm's terms: per skeleton of `_words`, its `phon` match and its `phw`
    match ("" for none). A word in script searches every phon column, and phw (the other Latin
    words' skeletons) exactly; a Latin word the Devanagari and Malayalam words'
    (index.PHON_SCRIPT), and the Latin names' and phw exactly only when the keyword arm finds
    no page for it ("biriyani" meets "biryani"), so English never counts twice. A skeleton
    under VARIANT_MIN letters never meets Latin words. A Devanagari word, and a Latin word of a
    query with two Hindustani function words (`_HINDUSTANI`), also meet an Urdu page by
    its consonant key, inside the same phon match (a Latin word's 3-letter key only when no page
    has the word). An Arabic-script word's keys meet a Hindi page's, in phw. A Latin word with an
    Arabizi digit, or any Latin word of a Finglish or Arabizi query, also meets a Persian or
    Arabic page's keys (`ARABIC_MARK`) the same way, and an Arabic-script word the keys of an
    Arabizi page, in phw. shortcut: so with
    "biryani" and "biriyani" both in a vault, each finds only its own spelling by sound (the
    other by meaning); matching per page (phw rowid NOT IN the word's fts match) would, at the
    cost of English sound-alikes (card and cart, sleep and slip). `marks`: the gate (`_marks`),
    decided by the caller from the text the user typed (a parsed topic has lost its function
    words); None: decided from `query`."""
    out = []
    if marks is None:
        marks = _marks(query)
    for w in query_words._words(query):
        script = translit.INDIC.search(w)
        for s in WORD_RE.findall(translit.skeleton(w)):
            if RUN_RE.search(s):  # Han and Thai have no sound skeleton: the han columns cover them
                continue
            out.append(_phon_term(index, w, s, script, marks))
    return list(dict.fromkeys(out))


def _keys(word: str, skeleton: str, script, marks: str) -> list[tuple[str, str]]:
    """The (mark, consonant key) pairs a Devanagari word, or a Latin word of a query that reads as
    Roman Urdu (`marks` holds `KEY_MARK`) or Finglish and Arabizi (`ARABIC_MARK`), meets pages by;
    a Latin word with an Arabizi digit meets Persian and Arabic pages in any query."""
    if script:
        key = translit.cons_key(skeleton) if "\u0900" <= word[0] <= "\u097f" else ""
        return [(translit.KEY_MARK, key)] if key else []
    if not word.isascii():
        return []
    keys = [(translit.KEY_MARK, translit.latin_key(word))] if translit.KEY_MARK in marks else []
    if translit.is_arabizi(word) or translit.ARABIC_MARK in marks and word.isalpha():
        keys += [(translit.ARABIC_MARK, k) for k in translit.latin_arabic_keys(word)]
    return keys


def _phw_match(word: str, skeleton: str, variant: bool, keys: list[str], marks: str) -> str:
    """The phw match of a word: its skeleton when it may meet Latin words, a Latin word's
    `ARABIC_MARK` keys (`keys`, from `_keys`), and an Arabic-script word's keys, which meet a
    Hindi page's (`KEY_MARK`) and, in a query that is no Urdu (`ARABIC_SCRIPT` in `marks`), a
    Persian, Arabic or Arabizi page's (`ARABIC_MARK`; its article and final ة left out too)."""
    terms = [f'"{skeleton}"'] if variant else []
    terms += [f'"{translit.ARABIC_MARK}{k}"' for k in keys]
    if translit.ARABIC_WORD.fullmatch(word):
        terms += [f'"{translit.KEY_MARK}{k}"' for k in translit.arabic_keys(word)]
        if ARABIC_SCRIPT in marks:
            found = {k for f in translit.arabic_forms(word) for k in translit.arabic_keys(f)}
            terms += [f'"{translit.ARABIC_MARK}{k}"' for k in sorted(found)]
    return " OR ".join(terms)


def _phon_term(index: Index, word: str, skeleton: str, script, marks: str) -> tuple[str, str]:
    """The (phon match, phw match) of one skeleton `skeleton` of `word`; `script` is set for a
    word in Devanagari or Malayalam, `marks` is the query's gate (`_marks`). The consonant key
    (`translit.cons_key`) of `KEY_MARK` is ORed into the phon match, so it meets an Urdu page's
    key and adds no term of its own; the `ARABIC_MARK` keys of a Latin word go into the phw match,
    where a Persian, Arabic or Arabizi page's are, as do an Arabic-script word's keys (a Hindi
    page's too)."""
    t = f"{'{names body latin}' if script else PHON_SCRIPT} : {query_words._quoted([skeleton])[0]}"
    keys = _keys(word, skeleton, script, marks)
    # whether the keyword arm has no page for the word: asked once, and only when it decides
    unseen = (
        not script
        and (
            len(skeleton) >= translit.VARIANT_MIN
            or any(len(k) == translit.KEY_MIN for _, k in keys)
        )
        and not index.fts_any(" OR ".join(query_words._quoted([word])))
    )
    variant = len(skeleton) >= translit.VARIANT_MIN and (script or unseen)
    terms = [t]
    if variant and not script:
        terms.append(f'latin : "{skeleton}"')
    # a key of 4+ letters, or of 3 when no page has the word
    kept = [
        (m, k)
        for m, k in keys
        if len(k) >= translit.KEY_SURE or len(k) == translit.KEY_MIN and (unseen or script)
    ]
    terms += [f'{PHON_SCRIPT} : "{m}{k}"' for m, k in kept if m == translit.KEY_MARK]
    arabic = [k for m, k in kept if m == translit.ARABIC_MARK]
    return f"({' OR '.join(terms)})", _phw_match(word, skeleton, variant, arabic, marks)


def _cover(
    index: Index, query: str, phon: bool = False, marks: str | None = None
) -> dict[str, float]:
    """Page id -> share of the query's terms it matches (pages matching none are absent);
    `phon`: of its phonetic terms, in the phonetic arm; `marks` as in `_phon_terms`."""

    def ids(table: str, match: str) -> set[str]:
        if not match:
            return set()
        if table == "phw":
            return set(index.phw_match(match))
        if table == "fts":
            return set(index.fts_ids(match))
        return {i for i, _ in index.phon_match(match)}

    hits = (
        [ids("phon", p) | ids("phw", w) for p, w in _phon_terms(index, query, marks)]
        if phon
        else term_sets(index, query)
    )
    n: dict[str, int] = {}
    for h in hits:
        for i in h:
            n[i] = n.get(i, 0) + 1
    return {i: c / len(hits) for i, c in n.items()}


def term_sets(index: Index, query: str) -> list[set[str]]:
    """The pages that hold each of the query's terms (`query_words._terms`), in term order. The
    last query's sets are kept per index generation (the cover and the E-S18 pair read the same
    ones); callers only read them."""
    terms = query_words._terms(query)
    slot = index.memo("term_sets_last", lambda: [None])
    hit = slot[0]  # one read: another thread may replace slot[0] between two reads
    if hit is None or hit[0] != terms:
        hit = slot[0] = (terms, [set(index.fts_ids(t)) if t else set() for t in terms])
    return hit[1]


def pair_pages(
    index: Index,
    query: str,
    best: list[str],
    min_cover: float,
    partners: dict[str, list[str]] | None = None,
) -> set[str]:
    """E-S18: the pages of `best` (the top keyword hits) that hold, together with a partner, at
    least `min_cover` of the query's terms; the partner counts too. The two facts of a multi-hop
    question each hold only some of its terms, so neither passes the cover rule alone. A partner
    is another page of `best`, or with `partners` ({page: pages that share a rare name with it})
    one of those; each page must hold a term of the query that the other lacks, so a page whose
    terms the other already holds is no pair."""
    sets = term_sets(index, query)
    if len(sets) < 2 or not best:
        return set()
    need = min_cover * len(sets)
    held: dict[str, set[int]] = {}

    def terms(i: str) -> set[int]:
        if i not in held:
            held[i] = {j for j, s in enumerate(sets) if i in s}
        return held[i]

    out: set[str] = set()
    for p in best:
        for q in best if partners is None else partners.get(p, ()):
            tp, tq = terms(p), terms(q)
            if q != p and tp - tq and tq - tp and len(tp | tq) >= need:
                out |= {p, q}
    return out


def _keyword(index: Index, query: str) -> Mapping[str, float]:
    """BM25 over the FTS index, any non-stopword term (OR), scaled so the best hit is 1. The last
    terms' scores are kept per index generation: the anchor (anchor.serve) asks again for the
    query the search just ranked, and a prime's second search (its keyphrase) has the same
    terms as the first; a common word's posting list costs ~70 ms at 10k pages. Callers only
    read the dict."""
    slot = index.memo("keyword_last", lambda: [None])
    terms = query_words._terms(query)
    hit = slot[0]
    if hit is None or hit[0] != terms:
        hit = slot[0] = (terms, _scaled(index, terms))
    return hit[1]


def _phonetic(index: Index, query: str, marks: str | None = None) -> dict[str, float]:
    """The phonetic arm: `_keyword` over the phonetic shadow (index.PHON_BM25), so "bharat" finds
    "भारत" and "भारत" finds a page named "Bharat". For transliterated names: a page meets each
    skeleton once,
    by phon or else by its Latin words (phw, index.PHW_BM25), so a name a page has in its title
    and body does not count twice. (Summing each term's BM25 is the ORed query's BM25.)
    `marks` as in `_phon_terms`."""
    s: dict[str, float] = {}
    for p, w in _phon_terms(index, query, marks):
        hit = dict(index.phon_match(p))
        for i, b in index.phw(w) if w else ():
            hit.setdefault(i, b)
        for i, b in hit.items():
            s[i] = s.get(i, 0.0) - b
    return _top_one(s)


def phonetic_ids(index: Index, query: str, typed: str) -> list[str]:
    """The pages the phonetic arm finds for `query` (a parsed topic), best first: the quick
    search's romanised words ("padhai" finds "पढ़ाई"). `typed` is what the user typed, which
    decides the key marks (`_marks`, loose: a box holds short queries, one Hindustani word
    such as "meri" is enough to read Roman Urdu)."""
    hits = _phonetic(index, query, _marks(typed, loose=True))
    return sorted(hits, key=hits.__getitem__, reverse=True)


def _scaled(index: Index, terms: list[str]) -> Mapping[str, float]:
    """The OR of `terms` scaled to its best hit. From the hot postings it is a `ScaledHits`, which
    makes a Python object only for the hits a caller reads (`_rank`'s keyword-only walk reads the
    best few of tens of thousands); else the dict."""
    if not terms:
        return {}
    match = f"({' OR '.join(terms)})"
    if (hits := index.scaled_hits(match)) is not None:
        return hits
    got = index.fts_scores(match)
    top = max((-b for _, b in got), default=0.0)  # _top_one, in one pass
    return {i: -b / top for i, b in got} if top > 0 else {}


def _top_one(s: dict[str, float]) -> dict[str, float]:
    top = max(s.values(), default=0.0)
    return {i: v / top for i, v in s.items()} if top > 0 else {}


# ---- E-RARE: rare query terms ------------------------------------------------------------------
# A fixed rule (docs/benchmarks/prereg/E-RARE.md), tuned to nothing: a query word that is no
# stopword, is at least RARE_MIN_LEN letters long or holds a digit, and sits in between 1 and
# `rare_df_cut` pages of the vault.

RARE_DF_FLOOR = 5  # a term held by this many pages or fewer is rare in any vault
RARE_MIN_LEN = 4  # a shorter word is rare only with a digit in it ("2231" of "INV-2231")
RARE_DECILE = 0.10  # the vault's top-decile IDF: the df that its rarest tenth of terms reach
RARE_PER_TERM = 3  # pages one rare term pins


def _decile_df(index: Index) -> int:
    """The df under which the vault's rarest RARE_DECILE of terms fall, from the index's term
    counts (the store's own count: pages a view withholds are not taken off, a rule this rough
    needs no more). IDF falls as df rises, so the top-decile IDF is the df at the bottom decile."""
    rows = index.df_histogram()
    total, seen = sum(c for _, c in rows), 0
    for df, c in rows:
        seen += c
        if seen >= RARE_DECILE * total:
            return df
    return 0


def rare_df_cut(index: Index) -> int:
    """max(RARE_DF_FLOOR, the df of the vault's top-decile IDF), once per index generation."""
    return max(RARE_DF_FLOOR, index.memo("rare_df_decile", lambda: _decile_df(index)))


def rare_terms(index: Index, query: str) -> list[str]:
    """The rare terms of `query` in the order they come, each once: non-stopwords (`_words`) of
    RARE_MIN_LEN letters or a digit, whose df is 1 to `rare_df_cut`. A word the index does not
    hold (df 0), and a Han word (its terms are bigrams), is never rare."""
    words = [
        w
        for w in dict.fromkeys(query_words._words(query))
        if (len(w) >= RARE_MIN_LEN or any(c.isdigit() for c in w)) and not RUN_RE.search(w)
    ]
    if not words:
        return []
    df = index.vocab(words)[1]
    cut = rare_df_cut(index)
    return [w for w in words if 1 <= df.get(w, 0) <= cut]


def rare_pages(
    index: Index, query: str, marks: str | None, w_phon: float, usable=None
) -> dict[str, float]:
    """The pages E-RARE's arms B and C pin, {page id: score} best first (ties by id): per rare
    term (`rare_terms`) its top RARE_PER_TERM pages by exact BM25 (scaled so the term's best is
    1) or phonetic BM25 (scaled the same, x `w_phon`), each page keeping its better score. A page
    counts only when it also holds another content term of the query, or the query has at most
    2 content terms. A page two terms pin keeps the higher score. `w_phon`: fusion_table.W_PHON.
    `usable(id)`: False for a page the query's filters drop; it takes none of the term's slots."""
    rare = rare_terms(index, query)
    if not rare:
        return {}
    words = list(dict.fromkeys(query_words._words(query)))
    out: dict[str, float] = {}
    for t in rare:
        got = index.fts_scores(f'"{t}"')
        top = max((-b for _, b in got), default=0.0)
        score = {i: -b / top for i, b in got} if top > 0 else {}
        for i, v in _phonetic(index, t, marks).items():
            score[i] = max(score.get(i, 0.0), w_phon * v)
        ranked = sorted(score, key=lambda i: (-score[i], i))
        best = [i for i in ranked if usable is None or usable(i)][:RARE_PER_TERM]
        if len(words) > 2 and (others := [w for w in words if w != t]):
            holds = set(index.fts_ids(" OR ".join(query_words._quoted(others))))
            best = [i for i in best if i in holds]
        for i in best:
            out[i] = max(out.get(i, 0.0), score[i])
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))
