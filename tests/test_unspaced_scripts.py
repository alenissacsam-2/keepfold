"""Thai, Lao, Khmer and Burmese put no spaces between words: a note's run is one token to
`WORD_RE` and to FTS5, so a word inside it was never found. The index now keeps overlapping
bigrams of the run's units (a base character with its marks) in the Han columns, and a query word
is turned into the same bigrams."""

import hashlib
import json
import sqlite3
import unicodedata

import pytest
from conftest import FIXTURES, FakeEmbed, note

from keepfold import semantic, textnorm
from keepfold.catalog import Catalog
from keepfold.index import FTS_TOKENIZE, Index, fts_query
from keepfold.mcp_server import Keepfold
from keepfold.textnorm import WORD_RE, han_text, normalize_for_search, run_bigrams, run_units
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# "the maths homework on Monday" in each script; the word "mathematics" sits inside the run
TH = "การบ้านคณิตศาสตร์วันจันทร์"
LO = "ວຽກບ້ານຄະນິດສາດມື້ຈັນ"
KM = "កិច្ចការផ្ទះគណិតវិទ្យាថ្ងៃច័ន្ទ"
MY = "အိမ်စာသင်္ချာတနင်္လာနေ့"
RUNS = {"th": TH, "lo": LO, "km": KM, "my": MY}
WORDS = {"th": "คณิตศาสตร์", "lo": "ຄະນິດສາດ", "km": "គណិតវិទ្យា", "my": "သင်္ချာ"}


# ---- what WORD_RE and FTS5 do with a run today (the probe) -------------------------------


@pytest.mark.parametrize("code", RUNS)
def test_a_run_is_one_token_to_word_re_and_to_fts5(code):
    run = RUNS[code]
    assert WORD_RE.findall(normalize_for_search(f"{run} {run}")) == [run, run]
    db = sqlite3.connect(":memory:")
    db.execute(f'CREATE VIRTUAL TABLE t USING fts5(a, tokenize="{FTS_TOKENIZE}")')
    db.execute("CREATE VIRTUAL TABLE v USING fts5vocab(t, 'row')")
    db.execute("INSERT INTO t VALUES (?)", (f"{run} x",))
    assert sorted(r[0] for r in db.execute("SELECT term FROM v")) == sorted([run, "x"])
    # the word inside it is no token, so unicode61 alone never finds it
    assert not db.execute("SELECT 1 FROM t WHERE t MATCH ?", (f'"{WORDS[code]}"*',)).fetchall()


def test_marks_stay_inside_the_token():
    for s in ("น้ำ ก็", "ក្រុម ច័ន្ទ", "မြန်မာ တနင်္လာနေ့", "ມື້ ບ້ານ"):
        assert WORD_RE.findall(s) == s.split()


def test_digits_of_these_scripts_are_words_of_their_own_and_stay_out_of_the_runs():
    digits = {"th": "๑๒๓", "lo": "໑໒໓", "km": "១២៣", "my": "၁၂၃"}
    for code, d in digits.items():
        assert all(unicodedata.category(c) == "Nd" for c in d)
        assert WORD_RE.findall(d) == [d]  # the digit path: a word, no run
        assert han_text(d) == ""
        assert han_text(f"{RUNS[code]} {d}") == han_text(RUNS[code])  # not a token of the index
    assert han_text("ราคา๓๕") == "รา าค คา า ๓๕"  # glued to a run: a token of its own, like Latin


# ---- units ---------------------------------------------------------------------------------


def test_a_unit_is_a_base_character_with_every_mark_after_it():
    assert run_units("น้ำ") == ["น้", "ำ"]  # tone mark inside; sara am is a letter
    assert run_units("ก็เกี่ยว") == ["ก็", "เ", "กี่", "ย", "ว"]
    assert run_units("ມື້ຈັນ") == ["ມື້", "ຈັ", "ນ"]  # Lao
    assert run_units("မြန်မာ") == ["မြ", "န်", "မာ"]  # Burmese medial and asat
    assert run_units("ອ") == ["ອ"]


def test_a_stacked_cluster_is_never_split():
    # Khmer coeng + consonant, twice stacked, then a vowel
    assert run_units("ក្រុម") == ["ក្រុ", "ម"]
    assert run_units("ស្ត្រី") == ["ស្ត្រី"]
    # Burmese virama + consonant, and kinzi (nga + asat + virama + consonant)
    assert run_units("ဗုဒ္ဓ") == ["ဗု", "ဒ္ဓ"]
    assert run_units("သင်္ချာ") == ["သ", "င်္ချာ"]
    assert run_units("တနင်္လာ") == ["တ", "န", "င်္လာ"]


def test_bigrams_are_overlapping_units_and_a_one_unit_run_is_its_unit():
    assert run_bigrams("คณิต") == ["คณิ", "ณิต"]
    assert run_bigrams("ក្រុម") == ["ក្រុម"]
    assert run_bigrams("น้") == ["น้"] and run_bigrams("ก") == ["ก"]
    assert run_bigrams("数据库") == ["数据", "据库"]  # Han: a character per unit, as before


@pytest.mark.parametrize("code", RUNS)
def test_text_holds_the_bigrams_of_every_run_and_the_last_unit_alone(code):
    toks = han_text(f"{RUNS[code]} ok").split()
    units = run_units(RUNS[code])
    assert toks == [*run_bigrams(RUNS[code]), units[-1]]
    assert len(toks) == len(units)  # n-1 bigrams and the last unit


def test_han_text_of_thai_is_bigrams_of_units():
    assert han_text("คณิตศาสตร์") == "คณิ ณิต ตศ ศา าส สต ตร์ ร์"
    assert han_text("ก") == "ก"
    assert han_text("สาย38ไป") == "สา าย ย 38 ไป ป"  # Latin glued to a run is its own token
    assert han_text("สาย 38 ไป") == "สา าย ย ไป ป"  # one set off by spaces is left to unicode61
    assert han_text("၂၅ရက်").split()[0] == "၂၅"
    assert han_text("读书 การบ้าน") == "读书 书 กา าร รบ้ บ้า าน น"  # Han and Thai in one text


def test_no_other_text_adds_anything():
    for text in ("knapsack dp", "भारत का इतिहास", "കോഴിക്കോട് ബിരിയാണി", "café", "வணக்கம்", ""):
        assert han_text(text) == ""


def test_thai_text_never_loads_the_han_table(monkeypatch):
    def boom():
        raise AssertionError("table loaded")

    monkeypatch.setattr(textnorm, "_t2s", boom)
    assert han_text(TH) and han_text(MY) and han_text(KM) and han_text(LO)


def test_han_output_is_the_one_before_unspaced_scripts_joined():
    """han_text of every Chinese document and question of the bench fixture, hashed on the base
    commit ed44878e: Han is byte for byte what it was."""
    rows = []
    for name in ("docs", "questions", "heldout", "negatives-5dec"):
        for line in (FIXTURES / "bench" / f"{name}.jsonl").read_text("utf-8").splitlines():
            r = json.loads(line)
            if name == "docs" and "-zh" in r["id"]:
                rows += [r["title"], r["text"]]
            elif name != "docs" and r["lang"] == "zh":
                rows.append(r["q"])
    assert len(rows) == 95
    h = hashlib.sha256("\n".join(han_text(t) for t in rows).encode()).hexdigest()
    assert h[:16] == "58d2314b30cad380"


# ---- the query side --------------------------------------------------------------------------


def test_a_word_inside_a_run_is_a_phrase_of_bigrams_or_an_or_of_them():
    assert fts_query("คณิตศาสตร์") == '{hnames hbody} : "คณิ ณิต ตศ ศา าส สต ตร์"'
    assert fts_query("คณิต", any_word=True) == '{hnames hbody} : "คณิ" OR {hnames hbody} : "ณิต"'
    assert fts_query("ก") == '{hnames hbody} : "ก"*'  # a one-unit word is a prefix
    assert fts_query("ក្រុម") == '{hnames hbody} : "ក្រុម"'  # one bigram: both units
    assert fts_query("คณิตmath") == '{hnames hbody} : "คณิ ณิต" "math"*'
    assert fts_query("english words") == '"english"* "words"*'  # as before
    assert fts_query("数据库") == '{hnames hbody} : "数据 据库"'


# ---- the index, recall and prime ---------------------------------------------------------------

PAGES = {
    "th-math": ("การบ้านคณิตศาสตร์", f"{TH} ต้องส่งก่อนเที่ยง ข้อ 5 ถึง 12"),
    "th-lab": ("ห้องปฏิบัติการ", "รายงานการทดลองฟิสิกส์ต้องส่งวันศุกร์"),
    "lo-math": ("ວຽກບ້ານ", f"{LO} ຕ້ອງສົ່ງ"),
    "km-math": ("កិច្ចការផ្ទះ", f"{KM} ត្រូវប្រគល់"),
    "my-math": ("အိမ်စာ", f"{MY} အပ်ရမယ်"),
    "my-bus": ("ကျောင်းကား", "ကျောင်းကားစီးမယ်၊ ဗုဒ္ဓဟူးနေ့ ရက် ၂၅"),
    "en": ("Pasta", "A recipe from the kitchen."),
}


@pytest.fixture
def pages(root):
    for id, (title, body) in PAGES.items():
        note(root, f"notes/{id}.md", f"title: {title}\n", f"# {title}\n\n{body}")
    return root


def index(root) -> Index:
    v = Vault(root)
    return Index(v, Catalog.load(v))


def ids(hits):
    return [h["id"] for h in hits]


@pytest.mark.parametrize(
    "query, want",
    [
        ("คณิตศาสตร์", ["th-math"]),
        ("ຄະນິດສາດ", ["lo-math"]),
        ("គណិតវិទ្យា", ["km-math"]),
        ("သင်္ချာ", ["my-math"]),
        ("ฟิสิกส์", ["th-lab"]),
        ("ทดลอง", ["th-lab"]),
        ("ရက်", ["my-bus"]),
        ("บ้าน", ["th-math"]),
    ],
)
def test_find_finds_a_word_inside_a_run(pages, query, want):
    assert ids(index(pages).find(query)) == want


def test_a_stacked_cluster_does_not_meet_its_parts(pages):
    # "ဗုဒ္ဓ" (Buddha, in ဗုဒ္ဓဟူး) holds the stack ဒ္ဓ; the bare consonants never find it
    assert ids(index(pages).find("ဗုဒ္ဓဟူး")) == ["my-bus"]
    assert ids(index(pages).find("ဒဓ")) == []


def test_a_word_that_is_not_in_a_run_finds_nothing_and_english_is_as_before(pages):
    idx = index(pages)
    assert ids(idx.find("ภาษา")) == [] and ids(idx.find("pasta")) == ["en"]
    assert ids(idx.find("กว้าง")) == []  # shares no bigram with any page


def test_any_word_finds_by_a_shared_bigram(pages):
    assert "th-math" in ids(index(pages).find("คณิตวิทย์", any_word=True))


@pytest.mark.parametrize("embed", [None, FakeEmbed])
@pytest.mark.parametrize(
    "query, want",
    [("คณิตศาสตร์", "th-math"), ("ຄະນິດສາດ", "lo-math"), ("គណិតវិទ្យា", "km-math"), ("သင်္ချာ", "my-math")],
)
def test_recall_finds_a_word_inside_a_run(pages, query, want, embed):
    hits = semantic.recall(index(pages), query, embed and embed(), hops=0)
    assert ids(hits)[0] == want


def test_prime_finds_a_word_inside_a_run(pages, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    for prompt, want in (
        ("ช่วยดูโน้ตเรื่องคณิตศาสตร์ให้หน่อย", "th-math"),
        ("သင်္ချာအကြောင်း ဘာရေးထားလဲ", "my-math"),
        ("គណិតវិទ្យា", "km-math"),
        ("ຄະນິດສາດ", "lo-math"),
    ):
        out = Keepfold(Vault(pages)).keepfold_prime(prompt)
        assert f"[[{want}]]" in out["context"], prompt


def test_the_pages_hold_the_bigrams_in_the_han_columns(pages):
    from keepfold import index_cols

    cols, _ = index_cols.search_cols(("การบ้านคณิตศาสตร์", "", ""), [], "")
    assert cols[4] == han_text("การบ้านคณิตศาสตร์") and "คณิ" in cols[4].split()
    cols, _ = index_cols.search_cols(("Pasta", "", ""), [], "A recipe from the kitchen.")
    assert cols[4] == cols[5] == ""  # a page without them adds nothing


def test_title_matches_reads_han_and_thai_titles_by_bigrams(root):
    # a Han title or alias matches like the body does; a page that only mentions it does not
    note(root, "notes/zh-hw.md", "title: 数学作业\n", "# 数学作业\n\n周一交")
    note(root, "notes/zh-week.md", "title: 周报\n", "# 周报\n\n这周的数学作业很多")
    note(root, "notes/zh-alias.md", "title: Other\naliases: [微积分]\n", "# Other\n\nx")
    note(root, "notes/th-math.md", f"title: {TH}\n", f"# {TH}\n\nx")
    idx = index(root)
    assert idx.title_matches("数学作业", None) == ["zh-hw"]
    assert idx.title_matches("数学", None) == ["zh-hw"]  # a part of the title: a bigram phrase
    assert idx.title_matches("微积分", None) == ["zh-alias"]  # an alias
    assert idx.title_matches(WORDS["th"], None) == ["th-math"]
    assert ids(idx.find("数学作业")) == ["zh-hw", "zh-week"]  # find still reads bodies
