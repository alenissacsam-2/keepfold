"""Sindhi and Kashmiri in Perso-Arabic script, and the phonetic keys that follow from it: every
letter and sign of the two alphabets, real words against their usual Latin spelling, a Latin query
that finds a Sindhi and a Kashmiri note, and the pages of every other script, Urdu and Persian
included, unchanged."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from conftest import note

from keepfold import semantic, translit
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.textnorm import normalize_for_search as nfs
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
BENCH = Path(__file__).parent / "fixtures" / "bench"
GOLDEN = Path(__file__).parent / "fixtures" / "translit_arab_base.json"
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


def keys(word: str) -> tuple[str, ...]:
    """The keys a page of the text `word` stores for its Arabic-script words (mark left off); the
    page's mode (Sindhi, Kashmiri) follows its letters."""
    return {k[1:] for k in translit._urdu_keys(nfs(word)).split()}


# ---- every letter and sign --------------------------------------------------------------------
# Sindhi (Wikipedia "Sindhi alphabet", IPA column: aspirates are the letter plus h, implosives
# plain b d j g, ڃ the palatal n, ڱ the velar n, ڙ the flap r) and Kashmiri (Wikipedia "Kashmiri
# alphabet" and Wiktionary Module:ks-translit: the vowel letters as one vowel each).
SINDHI = {
    "ٻ": "b",
    "ڀ": "bh",
    "ٺ": "th",
    "ٽ": "t",
    "ٿ": "th",
    "ڄ": "j",
    "ڃ": "ny",
    "ڇ": "chh",
    "ڊ": "d",
    "ڏ": "d",
    "ڌ": "dh",
    "ڍ": "dh",
    "ڙ": "r",
    "ڦ": "ph",
    "ڪ": "k",
    "ڳ": "g",
    "ڱ": "ng",
    "ڻ": "n",
    "ڽ": "a",
}
KASHMIRI = {"ٲ": "a", "ٳ": "u", "ۄ": "o", "ۆ": "o", "ێ": "e", "ۍ": "i", "ؠ": "y"}
# The vowel signs and marks: Kashmiri's (ٔ ٕ ٖ ٗ ٚ ٛ ٟ) and the usual harakat. `textnorm` drops
# them all before any key is made, and a bare one is no letter, so they read as nothing.
SIGNS = "ٕٖٟٔٗٚٛ" + "َُِ"


@pytest.mark.parametrize(("letter", "reading"), [*SINDHI.items(), *KASHMIRI.items()])
def test_every_sindhi_and_kashmiri_letter_has_its_reading(letter, reading):
    assert translit._ARABIC[letter] == reading
    assert translit.ARABIC_WORD.fullmatch("ب" + letter + "ب")
    assert translit.URDU.search(letter)


@pytest.mark.parametrize("sign", SIGNS)
def test_a_vowel_sign_reads_as_nothing_and_normalisation_drops_it(sign):
    assert translit._ARABIC.get(sign, "") == ""
    assert nfs("ک" + sign + "ت") == "کت"


def test_the_sindhi_and_kashmiri_letters_are_not_in_urdu_persian_or_arabic_text():
    for name in ("ur", "fa", "ar"):
        for line in (BENCH / "docs.jsonl").read_text("utf-8").splitlines():
            doc = json.loads(line)
            if doc["id"].startswith(f"n-{name}-") or doc["id"].startswith(f"c-{name}-"):
                text = nfs(doc["title"] + doc.get("text", ""))
                assert not translit.SINDHI.search(text)
                assert not translit.KASHMIRI.search(text)


# ---- words ------------------------------------------------------------------------------------
# (script, Latin as a Sindhi or Kashmiri speaker types it). Sources: CLDR 49.0.0 sd and ks (days,
# months, relative days, language names; the Latin is the usual spelling, a Sindhi or Kashmiri
# Wikipedia title or news site), Wiktionary sd and ks entries for the rest. Only words whose
# key has KEY_MIN letters (a shorter one is never stored).
SINDHI_WORDS = [
    ("سنڌي", "sindhi"),
    ("سنڌ", "sindh"),
    ("ڪتاب", "kitab"),
    ("ڪراچي", "karachi"),
    ("حيدرآباد", "hyderabad"),
    ("ڇوڪرو", "chhokro"),
    ("ڇوڪري", "chhokri"),
    ("پڙهڻ", "parhan"),
    ("ڌرتي", "dharti"),
    ("سڀاڻي", "sabhani"),
    ("ڏکڻ", "dakhan"),
    ("ڪمپيوٽر", "computer"),
    ("ٽيبل", "table"),
    ("ڊاڪٽر", "doctor"),
    ("ڊسمبر", "disambar"),
    ("آگسٽ", "agast"),
    ("مارچ", "march"),
    ("اپريل", "april"),
    ("هفتي", "hafti"),
    ("مهيني", "mahini"),
    ("پهرين", "pahrin"),
    ("اسڪول", "iskul"),
    ("ٻاهر", "bahar"),
    ("ڪورس", "kors"),
    ("امتحان", "imtihan"),
    ("ڪلاس", "class"),
    ("ڦاٽڪ", "phatak"),
    ("خميس", "khamis"),
    ("ڇنڇر", "chhanchhar"),
    ("سومر", "sumar"),
    ("ڪهاڻي", "kahani"),
    ("پنهنجو", "panhnjo"),
]
KASHMIRI_WORDS = [
    ("کٲشُر", "koshur"),
    ("سِندی", "sindi"),
    ("ہفتہ", "hafta"),
    ("ژٔندرٕروار", "tsandrwar"),
    ("بۆموار", "bomvar"),
    ("بودوار", "budwar"),
    ("برؠسوار", "breswar"),
    ("بٹوار", "batwar"),
    ("جنوری", "january"),
    ("مارچ", "march"),
    ("اپریل", "april"),
    ("اگست", "august"),
    ("ستمبر", "sitambar"),
    ("اکتوٗبر", "october"),
    ("نومبر", "november"),
    ("دسمبر", "disambar"),
    ("سرینگر", "srinagar"),
    ("کتاب", "kitab"),
    ("اسکول", "iskul"),
    ("ڈاکٹر", "doctor"),
    ("امتحان", "imtihan"),
    ("ٹیبل", "table"),
    ("کمپیوٹر", "computer"),
    ("مہینہ", "mahina"),
    ("ہندوستان", "hindustan"),
    ("پاکستان", "pakistan"),
    ("ٹرین", "train"),
    ("مدرسہ", "madrasa"),
    ("حکومت", "hukumat"),
    ("مسجد", "masjid"),
    ("بازار", "bazar"),
    ("داخلہ", "dakhila"),
    ("شہر", "shahar"),
    ("سفر", "safar"),
    ("وقت", "waqt"),
    ("موسم", "mausam"),
]


def latin_key(latin: str) -> str:
    return translit.latin_key(latin)


@pytest.mark.parametrize(("script", "latin"), SINDHI_WORDS)
def test_a_latin_spelling_meets_a_sindhi_word_by_key(script, latin):
    assert len(latin_key(latin)) >= translit.KEY_MIN
    assert latin_key(latin) in keys(script + " ڪ")


@pytest.mark.parametrize(("script", "latin"), KASHMIRI_WORDS)
def test_a_latin_spelling_meets_a_kashmiri_word_by_key(script, latin):
    assert len(latin_key(latin)) >= translit.KEY_MIN
    assert latin_key(latin) in keys(script + " ٲ")


def test_there_are_30_words_of_each_language():
    assert len(SINDHI_WORDS) >= 30
    assert len(KASHMIRI_WORDS) >= 30


def test_a_kashmiri_page_reads_ژ_as_ts_and_as_z():
    page = keys("ژٔندرٕروار ٲ")
    assert latin_key("tsandrwar") in page
    assert latin_key("zandrwar") in page


def test_a_sindhi_page_reads_a_ه_after_a_letter_as_h_and_as_ah():
    assert latin_key("panhnjo") in keys("پنهنجو ڪ")  # breathy n: the Latin spelling's h is dropped
    assert latin_key("kahani") in keys("ڪهاڻي")  # a real h


# ---- every other page is as it was --------------------------------------------------------------
def h(x):
    return hashlib.sha1(json.dumps(x, ensure_ascii=False).encode()).hexdigest()[:16]


def rows(name):
    return [json.loads(line) for line in (BENCH / name).read_text("utf-8").splitlines() if line]


def test_pages_and_questions_of_the_older_languages_are_as_before_the_sindhi_pack():
    """`translit_arab_base.json` holds the hash of `columns` of each bench doc and of `skeleton`
    and the Arabic words' keys of each bench question, taken before Sindhi and Kashmiri were read.
    The new fixtures (`-sd-`, `-ks-`) are not in it."""
    base, bad = json.loads(GOLDEN.read_text("utf-8")), []
    docs = {d["id"]: d for d in rows("docs.jsonl")}
    for doc_id, want in base["docs"].items():
        d = docs[doc_id]
        if h(translit.columns(nfs(d["title"]), nfs(d.get("text", "")))) != want:
            bad.append(doc_id)
    qs = {
        q["id"]: q for f in ("questions", "heldout", "negatives-5dec") for q in rows(f + ".jsonl")
    }
    for q_id, want in base["questions"].items():
        t = nfs(qs[q_id]["q"])
        got = h(
            [
                translit.skeleton(t),
                [translit.arabic_keys(w) for w in translit.ARABIC_WORD.findall(t)],
            ]
        )
        if got != want:
            bad.append(q_id)
    assert not bad
    assert len(base["docs"]) == 863 and len(base["questions"]) == 900


@pytest.mark.parametrize(
    "text",
    [
        "امتحان کا نتیجہ کب آئے گا",
        "کتاب خانہ ہے",
        "این کتاب را خواندم و ژاله را دیدم",
        "ژاله گفت که می‌رود",
        "كتاب جديد في المكتبة",
        "ٹیبل ڈیسک ہے",
        "ژ",
    ],
)
def test_an_urdu_persian_or_arabic_text_gets_the_keys_it_got(text):
    """Without a Sindhi or Kashmiri letter nothing is read differently: the ژ of Persian stays z."""
    assert translit.ARABIC_WORD.search(text)
    assert translit.arabic_mode(nfs(text)) == ""


def test_a_sindhi_letter_makes_the_page_sindhi_and_a_kashmiri_one_kashmiri():
    assert translit.arabic_mode("ڪتاب") == "sd"
    assert translit.arabic_mode("کٲشُر") == "ks"
    assert translit.arabic_mode("ڪتاب ٲ") == "ks"


# ---- a Latin query finds the note ---------------------------------------------------------------
@pytest.fixture
def vault(tmp_path, home):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    for name, title, body in (
        ("sd-exam", "امتحان", "ڪيمسٽري جو امتحان خميس تي آهي ۽ ڪتاب ڏينهن ۾ ڏيو."),
        ("ks-exam", "امتحان", "کیمسٹری ہند امتحان بۆموار چھُ تہٕ کٲشُر کتاب آسہِ."),
        ("ur-exam", "امتحان", "جمعرات کو کیمسٹری کا امتحان ہے۔"),
        ("en", "chemistry notes", "the chemistry exam is on thursday."),
    ):
        note(root, f"notes/{name}.md", f'title: "{title}"\n', f"# {title}\n\n{body}")
    return root


def found(root, query):
    v = Vault(root)
    return [hit["id"] for hit in semantic.recall(Index(v, Catalog.load(v)), query, hops=0)]


def test_a_latin_query_finds_the_sindhi_note_and_the_kashmiri_note(vault):
    got = found(vault, "imtihan ka nateeja kab hai")
    assert "sd-exam" in got and "ks-exam" in got


def test_a_latin_query_with_a_sindhi_weekday_finds_the_sindhi_note_before_the_urdu_one(vault):
    got = found(vault, "khamis imtihan")
    assert got[0] == "sd-exam" and "ks-exam" not in got[:1]
