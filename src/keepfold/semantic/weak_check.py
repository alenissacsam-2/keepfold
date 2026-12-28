"""Find the query word that no hit answers, if any (`weak_word`).

Used to abstain when the top hits share only the question's frame with it. It treats kin words
such as "mother" specially: the hit itself must answer them, not only a pair or a sound-alike.
Everything here is a label on the answer; the hits stay as they are."""

from __future__ import annotations

import math
import os
import re

from keepfold.index import Index
from keepfold.textnorm import (
    HAN_RE,
    RUN_RE,
    WORD_RE,
    han_fold,
    normalize_for_search,
    run_bigrams,
)

from . import fusion_table, keyword_arm, query_words

__all__ = [
    "ZH_FRAME",
    "ZH_FUNC",
    "ZH_FUNC_CH",
    "WEAK_COVER",
    "INSTRUCTION_WORDS",
    "CHAT_WORDS",
    "ROMAN_FRAME",
    "_units",
    "_capitalised",
    "ML_QUESTION",
    "ML_LIST",
    "POSS",
    "POSS_MAXW",
    "_KIN_PAIRS",
    "_KIN_WORDS",
    "_KIN_JOIN",
    "_ZH_PAIR",
    "_ZH_KIN",
    "_ZH_KIN_HEAD",
    "_outside_pair",
    "_one_edit",
    "_frame",
    "_poss_heads",
    "weak_word",
]

# the zh twin of ROMAN_FRAME: the "can you tell me / I want to know" frame of a Chinese question,
# left out of the content words of origin's paste overlap (never of search ranking)
ZH_FRAME = re.compile("你能告诉我|你可以告诉我|能告诉我|请告诉我|告诉我|我想知道|请问|你知道")
# function words a Chinese question glues into its bigrams (我现 在住 分别): cut in weak_word only
ZH_FUNC = re.compile("现在|分别|是不是")
ZH_FUNC_CH = frozenset("的和是在我你了吗呢们与及")

WEAK_COVER = 0.45  # the share of the query's IDF weight a top hit needs to not be weak
# what a request asks an AI app to do, not what it is about: "review my SQL query" is about SQL
# (keepfold_prime gets requests; loop_eval's Related lost a page to "review", 2 Dec)
INSTRUCTION_WORDS = frozenset(
    (
        "write",
        "make",
        "help",
        "explain",
        "review",
        "recommend",
        "suggest",
        "plan",
        "create",
        "build",
        "draft",
        "check",
        "debug",
        "find",
        "list",
        "summarise",
        "summarize",
        "compare",
        "convert",
        "translate",
        "generate",
        "prepare",
        "improve",
        "update",
        "quiz",
        "teach",
        "solve",
        "revise",
        "practise",
        "practice",
        "study",
        "learn",
        "please",
        "need",
        "want",
        "give",
        "tell",
        "show",
        "using",
        "setup",
    )
) | frozenset(
    normalize_for_search(w)
    for w in (
        # the same request verbs in Hindi and Malayalam, in their common forms (search, find, tell,
        # explain, show, write, make, remember), from the grammar
        "खोज खोजो खोजें खोजना खोजने खोजिए ढूंढ ढूंढो ढूंढें ढूंढना ढूंढने ढूंढिए ढूँढो बताओ बताएं "
        "बताइए बताना समझाओ समझाइए समझाना दिखाओ दिखाइए लिखो लिखिए बनाओ बनाइए याद "
        "കണ്ടെത്തുക കണ്ടെത്തൂ കണ്ടെത്തുന്ന കണ്ടെത്തി തിരയുക തിരയൂ പറയൂ പറയുക പറഞ്ഞു തരൂ "
        "കാണിക്കൂ കാണിക്കുക വിശദീകരിക്കുക വിശദീകരിക്കൂ എഴുതൂ എഴുതുക ഓർമ്മ"
    ).split()
)
# the chat around a request: greetings, politeness, request framing, connectives, time adverbs.
# Chosen by category before measuring (2 Dec): a lead-in such as "sorry to bother you
# again, ..." flagged 16 of 147 answerable bench questions weak on "sorry"; without these, 0
CHAT_WORDS = frozenset(
    """hey hello thanks thank sorry kindly okay quick quickly short brief
briefly simple simply question questions asking ask asked wondering curious bother again also
just really because since though although while before after during until unless whether today
tomorrow yesterday tonight now later soon already still yet morning evening night week""".split()
)


# The same frame romanised, for weak_word only (the ranking keeps these words: "kya", "mein"
# went nowhere or down there, see QUESTION_WORDS): a Hinglish or Manglish question's question
# words, pronouns, postpositions, helper verbs and request verbs, chosen from the grammar. A page
# holds almost none of them, so each counted as a missing word of top IDF weight, and a question
# whose content words the top page holds still read as weak ("mera commute ka shuttle pass kaun
# sa hai"). weak_word drops one that no page holds; one a page holds counts as any word. `nu`,
# `ine`, `yude`... are the case suffixes of "dinner-nu", "doctor-ine" (WORD_RE splits at the
# hyphen).
ROMAN_FRAME = frozenset(
    """
kya kaun kaunsa kaunsi kaunse kis kisne kisko kisi kahan kab kaise kyun kyon kitna kitni kitne
jahan wahan yahan jab tab us un unke unka uski uska iska iske isliye is ye woh wo unhe unko sa
si ne ko ka ki ke mein me par pe se hai hain tha thi hoga hogi honge ho hoon hun aur ya bhi toh
ab mera meri mere mujhe main hum humne aap tum apna apni apne baare liye
kar karo karna karne kijiye bata batao bataiye batana bana banao banau banaiye
sakte sakta sakti sakein
entha enthanu enthu enthokke entokke ethu ethokke ethanu evide evideya eppozha eppozhaanu eppol
eppozhekku engane aaru aano aanu aanennu undu undo illa illaa oru ee aa ente enikku enne njan
njaan ninte nee ningal ivayokke athu ithu ippo ippol ennu ennaal
parayamo parayoo parayu tharamo tharoo cheyyamo cheyyoo cheyyaan
nu inu ine ode yude ude ile yil ilaanu
""".split()
)


def _units(word: str) -> list[str]:
    """`word` as weak_word weighs it: a word with Han or a Thai, Lao, Khmer or Myanmar run as its
    Latin bits and its runs' bigrams, the terms the index matches (`han_terms`). Whole, an
    unspaced Chinese question is one word, and some page always holds one of its bigrams, so it
    could never be missing."""
    if not RUN_RE.search(word):
        return [word]
    return [
        u
        for i, p in enumerate(re.split(f"({RUN_RE.pattern})", word))
        if p
        for u in (run_bigrams(han_fold(p) if HAN_RE.match(p) else p) if i % 2 else [p])
    ]


def _capitalised(query: str) -> set[str]:
    """The query's words written with a capital (Amazon, KPMG, GraphQL), lowercased as `_words`
    has them: names, which a page about the same thing would hold, by letters or sound."""
    return {
        t.lower()
        for t in WORD_RE.findall(HAN_RE.sub(" ", normalize_for_search(query)))
        if t[0].isupper()
    }


# A Malayalam question word glued to its suffix (എന്താണെന്ന്, എവിടെയാണ്) or to the request
# ending ാമോ ("could you say"), and the list word എന്നിവ: frame, as the bare forms are. ആര (who)
# is left out: it starts ആരോഗ്യം (health).
ML_QUESTION = re.compile("^(?:എന്ത|എവിട|എപ്പോ|എത്ര|ഏത)|ാമോ$")
ML_LIST = frozenset((normalize_for_search("എന്നിവ"),))
# first-person possessives: the word after one is what the question is about
POSS = frozenset(normalize_for_search(w) for w in "my mera meri mere ente मेरा मेरी मेरे എന്റെ".split())
POSS_MAXW = (
    5  # fitted on MemLife dev: 95 of the 96 possessive questions have at most 5 content words
)


# Two kin words side by side name a pair of relatives, not either one ("mom and dad", "माँ-पापा",
# "mummy-papa"): a chat line about the parents holds "mom" and says nothing about her (10 of 96
# possessive-question misses: "meri mummy ka naam" read as answered). Each tuple is one
# pair's two sides.
_KIN_PAIRS = tuple(
    (
        frozenset(normalize_for_search(w) for w in a.split()),
        frozenset(normalize_for_search(w) for w in b.split()),
    )
    for a, b in (
        (
            "mom mum mummy mommy mama mother maa mataji माँ मां मॉम मम्मी मा माता माताजी अम्मा",
            "dad daddy papa pappa father baap pitaji पापा पिता पिताजी बाप बापू अब्बा",
        ),
        ("brother bro bhai bhaiya भाई भैया भइया", "sister sis behen behan didi बहन बहिन दीदी"),
        ("grandmother grandma dadi nani दादी नानी", "grandfather grandpa dada nana दादा नाना"),
    )
)
_KIN_WORDS = frozenset().union(*(a | b for a, b in _KIN_PAIRS))
_KIN_JOIN = frozenset(normalize_for_search(w) for w in "and aur n और व तथा".split())
# the same in Han: a pair glued into one word, and the kin terms that take no 的 after 我
_ZH_PAIR = re.compile(
    "爸爸妈妈|妈妈爸爸|爸爸和妈妈|妈妈和爸爸|爸妈|妈爸|父母|爹妈|爹娘|兄弟姐妹|"
    "哥哥姐姐|姐姐哥哥|兄妹|姐弟|兄弟|姐妹|爷爷奶奶|奶奶爷爷|外公外婆|外婆外公"
)
_ZH_KIN = (
    "妈妈|爸爸|姐姐|哥哥|弟弟|妹妹|爷爷|奶奶|外公|外婆|姥姥|姥爷|叔叔|阿姨|舅舅|姑姑|姨妈|"
    "伯父|伯母|儿子|女儿|老公|老婆|丈夫|妻子|妈|爸|姐|哥|弟|妹"
)
_ZH_KIN_HEAD = re.compile(f"我({_ZH_KIN})(?=的)")


def _outside_pair(index: Index, id: str, w: str) -> bool:
    """Whether page `id` holds the kin word `w` other than as half of a kin pair (_KIN_PAIRS,
    _ZH_PAIR). A page with no pair is as `held` has it. shortcut: a pair split by a line break
    or a longer list ("mom, dad and Sam") still counts as the pair, never as the mother."""
    text = han_fold(normalize_for_search(index._notes[id]["body"].lower()))
    text = re.sub(r"\w+-(?:…|\.\.\.)", " ", text)  # a title cut mid-pair: "mummy-…"
    toks = WORD_RE.findall(text)
    drop = set()
    for i, t in enumerate(toks):
        j = i + 1 + (i + 1 < len(toks) and toks[i + 1] in _KIN_JOIN)
        if j < len(toks) and any(
            (t in a and toks[j] in b) or (t in b and toks[j] in a) for a, b in _KIN_PAIRS
        ):
            drop |= {i, j}
    rest = [
        _ZH_PAIR.sub(" ", t) if HAN_RE.search(t) else t for i, t in enumerate(toks) if i not in drop
    ]
    if HAN_RE.search(w):
        return any(w in t for t in rest)
    # a looser spelling ("mumy") counts at 4+ letters only; a page whose other "माँ" sits in a
    # cut title ("माँ-…", dropped above) shows no token, so it holds nothing
    return any(t == w or (min(len(t), len(w)) >= 4 and _one_edit(t, w)) for t in rest)


def _one_edit(a: str, b: str) -> bool:
    """Whether `a` and `b` differ by at most one letter changed, added or dropped."""
    i = len(os.path.commonprefix([a, b]))
    return a[i + 1 :] == b[i + 1 :] or a[i + 1 :] == b[i:] or a[i:] == b[i + 1 :]


def _frame(w: str) -> bool:
    """A word of the question's grammar, not its topic (see ROMAN_FRAME)."""
    if w in ROMAN_FRAME or w in ML_LIST or ML_QUESTION.search(w):
        return True
    return len(w) == 2 and bool(HAN_RE.fullmatch(w)) and not ZH_FUNC_CH.isdisjoint(w)


def _poss_heads(query: str, words: list[str]) -> tuple[list[str], list[str]]:
    """The content words (of `words`) right after a first-person possessive ("my passport":
    passport), and the 1-2 Han characters after 我的 up to the next 的 ("我的护照到期日": 护照).
    The next token alone is no head: "my four road trips", "my own" have none."""
    toks = WORD_RE.findall(normalize_for_search(query.lower()))
    latin = [
        t
        for a, t in zip(toks, toks[1:], strict=False)
        if a in POSS and t in words and not _frame(t)
    ]
    han = [
        h
        for run in HAN_RE.findall(han_fold(query))
        for j in range(len(run))
        if run.startswith("我的", j) and (h := run[j + 2 :].split("的")[0][:2])
    ]
    han += [m[1] for run in HAN_RE.findall(han_fold(query)) for m in _ZH_KIN_HEAD.finditer(run)]
    return latin, han


def weak_word(index: Index, query: str, hits: list[dict], embed=None) -> str:
    """A query word of 4+ letters (a Han bigram counts as one, `_units`) that no page has, by
    letters or sound, when none of the top 3 `hits` holds WEAK_COVER of the query's IDF weight
    or a query word in its title (a Han title: 3 characters of the query in a row) ("" otherwise).
    A name in no page (`_capitalised`) ends the title escape: "when is my Amazon interview" shares
    only "interview" with the title "Infosys interview". With a counting cosine only such a
    name counts, since the cosine of a near miss clears the floor (6 Dec: the lifecycle
    bench's "did I ever" questions, 12 of 17 words-only fails by the title escape, 3 Chinese
    with no missing word ever). Measured on the bench (2 Dec): it flags 3 of the 5 no-answer
    questions that get hits ("piano class fees" in Malayalam) and 3 of 135 answered ones,
    where "any word in no page" alone flagged 48.
    The possessed head: a short question's word right after "my" (`_poss_heads`; 3
    letters count) that no page has is the missing word whatever the cover or the titles, since
    "my passport expiry date" is about the passport and a page that shares only "expiry" and
    "date" is a neighbour. A question over POSS_MAXW content words keeps today's verdict. A label
    only: the hits stay."""
    if not hits:
        return ""
    q, words, runs = _candidate_words(query)
    names = _capitalised(query)
    counting = embed is not None and fusion_table.cosine_counts(query, embed)
    has = _PagesHolding(index)
    if head := _missing_possessed_head(index, has, query, q, words):
        return head
    if counting and not names.intersection(words):
        return ""
    # a frame word no page holds is no evidence: it weighs top IDF and could be the missing word
    words = [w for w in words if has[w] or not _frame(w)]
    gaps = [w for w in words if not has[w] and len(w) * (1 + bool(RUN_RE.match(w))) >= 4]
    name = next((w for w in gaps if w in names), "")
    if not gaps or counting and not name:
        return ""
    if _top_hit_answers(index, has, hits[:3], words, runs, name):
        return ""
    return name or gaps[0]


class _PagesHolding(dict):
    """word -> the pages that hold it, by letters or sound. Asked once per word, when first read."""

    def __init__(self, index: Index):
        super().__init__()
        self.index = index

    def __missing__(self, word: str) -> set[str]:
        pages = self[word] = set(keyword_arm._cover(self.index, word)) | set(
            keyword_arm._cover(self.index, word, phon=True)
        )
        return pages


def _candidate_words(query: str) -> tuple[str, list[str], list[str]]:
    """(the query with its Han folded, the words worth checking, the Han runs among them). The
    words leave out request verbs, chat words, and the grammar of a Chinese question; a Han word
    counts as its Latin bits and its Han runs' bigrams (`_units`)."""
    q = han_fold(query) if HAN_RE.search(query) else query
    qw = ZH_FUNC.sub(" ", ZH_FRAME.sub(" ", q)) if HAN_RE.search(q) else q
    words = list(dict.fromkeys(w for w in query_words._words(qw) if w not in INSTRUCTION_WORDS))
    words = [w for w in words if w not in CHAT_WORDS] or words
    runs = [r for w in words for r in HAN_RE.findall(han_fold(w))]
    words = list(dict.fromkeys(u for w in words for u in _units(w)))
    return q, words, runs


def _held_head(index: Index, has: _PagesHolding, word: str) -> bool:
    """Whether a page holds `word`, but a page that holds a kin word only as half of a pair does
    not: "mother" must be answered by the hit itself, not by a hit about "mom and dad"."""
    kin = word in _KIN_WORDS or (HAN_RE.search(word) and any(c in _ZH_KIN for c in word))
    return any(not kin or _outside_pair(index, i, word) for i in has[word])


def _missing_possessed_head(
    index: Index, has: _PagesHolding, query: str, q: str, words: list[str]
) -> str:
    """The possessed head no page holds, or "". A short question's word right after "my"
    (`_poss_heads`; 3 letters count) is what it is about: "my passport expiry date" is about the
    passport, and a page that shares only "expiry" and "date" is a neighbour. A question over
    POSS_MAXW content words has none."""
    if sum(not _frame(w) for w in words) > POSS_MAXW:
        return ""
    latin, han = _poss_heads(query, words)
    if head := next((w for w in latin if len(w) >= 3 and not _held_head(index, has, w)), ""):
        return head
    # a Han head is absent when no query bigram holding its first character is held
    units = dict.fromkeys(u for w in query_words._words(q) for u in _units(w))
    return next(
        (h for h in han if not any(_held_head(index, has, u) for u in units if h[0] in u)), ""
    )


def _idf_weights(index: Index, has: _PagesHolding, words: list[str]) -> dict[str, float]:
    """Each word's rarity in the vault, 0 for a frame word: "entha" and "parayamo" are in few
    pages, so rare, but are no evidence either way."""
    n = len(index._notes)
    return {w: 0.0 if _frame(w) else math.log((n + 1) / (1 + len(has[w]))) for w in words}


def _top_hit_answers(
    index: Index,
    has: _PagesHolding,
    hits: list[dict],
    words: list[str],
    runs: list[str],
    name: str,
) -> bool:
    """Whether one of the `hits` answers the query anyway: with no missing `name`, it holds
    WEAK_COVER of the query's IDF weight or a query word in its title."""
    idf = _idf_weights(index, has, words)
    total = sum(idf.values()) or 1.0
    # a Han title shares 3+ characters: 阿里 of 阿里巴巴 (Alibaba) is in 阿里云 (Aliyun)
    tris = {r[i : i + 3] for r in runs for i in range(len(r) - 2)}
    for h in hits:
        got = [w for w in words if h["id"] in has[w]]
        title = normalize_for_search(index._notes.get(h["id"], {}).get("title", "").lower())
        # a name in no page is the thing asked about: a hit holding only the other words answers
        # nothing ("how many ESOPs did Paystream give me" with no ESOPs anywhere)
        if not name and sum(idf[w] for w in got) / total >= WEAK_COVER:
            return True
        title = han_fold(title) if tris else title
        # a frame word ("ente") heads a romanised chat page's title and every question: no topic
        if not name and (
            any(w in title for w in got if not HAN_RE.match(w) and not _frame(w))
            or any(t in title for t in tris)
        ):
            return True
    return False
