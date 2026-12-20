"""Ol Chiki (Santali, U+1C5A-1C7D) read as Latin letters, so a Santali word typed in Latin letters
meets a page written in Ol Chiki. An alphabet: one letter, one sound, no inherent vowel."""

import json
import shutil
import unicodedata
from hashlib import sha256
from pathlib import Path

import pytest
from conftest import note

from keepfold import semantic, translit
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.textnorm import normalize_for_search
from keepfold.translit import columns, fold, skeleton, to_latin
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
BENCH = Path(__file__).parent / "fixtures" / "bench"
GOLDEN = Path(__file__).parent / "fixtures" / "olck_base.json"
LETTERS = [chr(c) for c in range(0x1C5A, 0x1C78)]
MODIFIERS = [chr(c) for c in range(0x1C78, 0x1C7E)]

# (Ol Chiki, the Latin spellings a speaker types). The Ol Chiki is from Wiktionary's Santali
# Swadesh list and Wikipedia's "Santali language" tables; the Latin is the Roman Santali of those
# tables where they give one (seta, iny, am, ale, alang, aben, ape, uni, mit, bar, pe, turui,
# are, gel, bir) and, for the rest, Zide's romanisation with its dots and hooks left off.
WORDS = [
    ("ᱥᱮᱛᱟ", ("seta",)),  # dog
    ("ᱤᱧ", ("iny", "in")),  # I
    ("ᱟᱢ", ("am",)),  # you
    ("ᱟᱞᱮ", ("ale",)),  # we
    ("ᱟᱞᱟᱝ", ("alang",)),  # we (inclusive)
    ("ᱟᱵᱮᱱ", ("aben",)),  # you two
    ("ᱟᱯᱮ", ("ape",)),  # you all
    ("ᱩᱱᱤ", ("uni",)),  # he, she
    ("ᱩᱱᱠᱤᱱ", ("unkin",)),  # they two
    ("ᱚᱠᱟ", ("oka",)),  # which
    ("ᱚᱠᱚᱭ", ("okoe", "okoy")),  # who
    ("ᱪᱮᱫ", ("ced", "ched", "cet")),  # what
    ("ᱢᱤᱫ", ("mit", "mid")),  # one
    ("ᱵᱟᱨ", ("bar",)),  # two
    ("ᱯᱮ", ("pe",)),  # three
    ("ᱛᱩᱨᱩᱭ", ("turui", "turuy")),  # six
    ("ᱟᱨᱮ", ("are",)),  # nine
    ("ᱜᱮᱞ", ("gel",)),  # ten
    ("ᱵᱤᱨ", ("bir",)),  # forest
    ("ᱦᱟᱴ", ("hat",)),  # market
    ("ᱫᱟᱜ", ("dak", "dag")),  # water
    ("ᱥᱮᱸᱜᱮᱞ", ("sengel", "segel")),  # fire
    ("ᱫᱟᱨᱮ", ("dare",)),  # tree
    ("ᱛᱤ", ("ti",)),  # hand
    ("ᱥᱟᱠᱟᱢ", ("sakam",)),  # leaf
    ("ᱵᱟᱦᱟ", ("baha",)),  # flower
    ("ᱢᱟᱨᱟᱝ", ("marang",)),  # big
    ("ᱦᱩᱰᱤᱧ", ("hudiny", "hudin")),  # small
    ("ᱡᱚᱢ", ("jom",)),  # eat
    ("ᱥᱟᱱᱛᱟᱲᱤ", ("santari", "santali", "santhali")),  # Santali
    ("ᱠᱚᱲᱟ", ("kora",)),  # boy
    ("ᱠᱩᱲᱤ", ("kuri", "kuli")),  # girl
    ("ᱵᱟᱝ", ("bang",)),  # not
    ("ᱡᱚᱛᱚ", ("joto",)),  # all
    ("ᱪᱟᱸᱫᱚ", ("cando", "chando")),  # moon
    ("ᱥᱤᱸᱜᱤ", ("singi", "sigi")),  # sun
    ("ᱠᱷᱟᱴᱚ", ("khato", "kato")),  # short
    ("ᱦᱚᱯᱚᱱ", ("hopon",)),  # child
    ("ᱮᱸᱜᱟ", ("enga", "ega")),  # mother
    ("ᱱᱟᱶᱟ", ("nawa", "nava")),  # new
    ("ᱥᱚᱡᱷᱮ", ("soje", "sojhe")),  # straight
    ("ᱵᱚᱦᱚᱜ", ("bohog", "bohok")),  # head
    ("ᱧᱩᱛᱩᱢ", ("nyutum", "nutum")),  # name
    ("ᱥᱟᱦᱮᱫ", ("sahed", "sahet")),  # breathe
]


@pytest.mark.parametrize("script, typed", [(s, t) for s, ts in WORDS for t in ts])
def test_a_santali_word_in_ol_chiki_meets_each_way_it_is_typed(script, typed):
    assert fold(typed) in skeleton(normalize_for_search(script)).split()  # one of its spellings


def test_there_are_enough_words():
    assert len(WORDS) >= 30


def test_an_ol_chiki_word_is_one_spelling_a_sound_and_no_inherent_vowel():
    assert to_latin("ᱛᱟᱞ") == "tal"
    assert to_latin("ᱛ") == "t"  # not "ta": an alphabet
    assert to_latin("ᱠ ᱞ") == "k l"
    assert to_latin("ᱢᱟᱨᱟᱝ") == "marang"


def test_every_ol_chiki_letter_reads_as_latin():
    for c in LETTERS:
        assert to_latin(c).strip(), hex(ord(c))
        assert fold(to_latin(c)), hex(ord(c))
    for c in MODIFIERS:  # a modifier adds a nasal, a gap or nothing, and stays in its word
        assert to_latin("ᱟ" + c).startswith("a"), hex(ord(c))
        assert len(to_latin("ᱠᱟ" + c + "ᱞ").split()) <= 3, hex(ord(c))


def test_the_vowels_the_consonants_and_the_modifiers():
    assert to_latin("ᱚ ᱟ ᱤ ᱩ ᱮ ᱳ") == "o a i u e o"
    assert to_latin("ᱛ ᱴ ᱝ ᱬ ᱱ ᱰ") == "t t ng n n d"
    assert to_latin("ᱧ").split() == ["ny", "n"] and to_latin("ᱲ").split() == ["r", "l"]
    assert to_latin("ᱮᱸᱜᱟ").split() == ["enga", "ega"]  # the nasal mark, typed or not
    assert to_latin("ᱫᱟᱜ").split() == ["dag", "dak"]  # a final ᱜ is also typed k
    assert to_latin("ᱜᱟᱰᱟ") == "gada"  # a ᱜ before a vowel stays g
    assert to_latin("ᱟᱹᱞᱤᱧ").split() == ["aliny", "alin"]  # we two, exclusive
    assert to_latin("ᱮᱹ") == "e"  # gaahlaa ttuddaag changes the sound, adds no letter
    assert to_latin("ᱮᱻ") == "e"  # relaa lengthens it
    assert to_latin("ᱡᱤᱵᱽ").split() == ["jib", "jip"]  # ahad ends a glottalised stop


def test_the_phaarkaa_joins_a_suffix_and_is_also_a_gap():
    assert sorted(to_latin("ᱥᱮᱛᱟᱼᱠᱤᱱ").split()) == ["kin", "seta", "setakin"]
    assert {fold("seta"), fold("kin"), fold("setakin")} == set(skeleton("ᱥᱮᱛᱟᱼᱠᱤᱱ").split())
    assert "gigoj" in to_latin("ᱜᱤᱜᱼᱚᱡ").split()  # a glottal guard inside a word


def test_ol_chiki_digits_and_punctuation_stay_out_of_a_word():
    assert to_latin("᱑᱒᱓ ᱟᱢ᱾ ᱟᱨ᱿").split() == ["᱑᱒᱓", "am", "ar"]
    assert to_latin(normalize_for_search("᱑᱒᱓ ᱟᱢ")) == "123 am"


def test_text_in_other_scripts_and_latin_is_left_alone():
    assert to_latin("Two Pointers, café") == "Two Pointers, café"
    assert to_latin("नमस्ते ᱟᱢ") == "namaste am"
    assert to_latin("മലയാളം ᱟᱢ") == "malayaalam am"


def test_words_of_two_scripts_with_no_space_between_stay_two_words():
    assert translit._words("ᱟᱢගෙදර") == ["ᱟᱢ", "ගෙදර"]


@pytest.mark.parametrize("word", [w for w, _ in WORDS])
def test_to_latin_of_what_it_returned_is_unchanged(word):
    once = to_latin(word)
    assert to_latin(once) == once


def test_different_words_stay_apart():
    assert not set(skeleton("ᱥᱮᱛᱟ").split()) & set(skeleton("ᱥᱮᱱᱟ").split())
    assert not set(skeleton("ᱵᱟᱨ").split()) & set(skeleton("ᱵᱟᱝ").split())


def test_columns_of_an_ol_chiki_page_hold_its_skeletons():
    names, body, latin, phw = columns("ᱥᱟᱱᱛᱟᱲᱤ", "ᱫᱟᱜ ᱥᱮᱛᱟ water")
    assert {fold("santali"), fold("santari")} <= set(names.split())
    assert {fold("dag"), fold("dak"), fold("seta")} <= set(body.split())
    assert "water" in phw.split() or "vater" in phw.split()
    assert not any(k.startswith(translit.KEY_MARK) for k in phw.split())


# ---- every other script reads as before --------------------------------------------------------


def _row(doc: dict) -> str:
    cols = columns(
        normalize_for_search(doc.get("title", "")),
        normalize_for_search(doc.get("text", "")),
        translit.assamese(doc.get("title", ""), doc.get("text", "")),
    )
    return sha256(json.dumps(cols, ensure_ascii=False).encode()).hexdigest()[:16]


def test_every_other_pages_phonetic_rows_are_what_they_were_before_ol_chiki():
    """`olck_base.json` holds the rows of every bench document that is neither Santali nor
    Manipuri, made on 918ab53b (the code before the Meitei Mayek and Ol Chiki readers)."""
    base = json.loads(GOLDEN.read_text("utf-8"))
    docs = [json.loads(x) for x in (BENCH / "docs.jsonl").read_text("utf-8").splitlines()]
    seen = [d for d in docs if d["id"] in base]
    assert len(seen) >= 800 and len(seen) == len(base)
    assert [d["id"] for d in seen if _row(d) != base[d["id"]]] == []


@pytest.mark.parametrize(
    "text",
    [
        "भारत का इतिहास बहुत पुराना है। ᱟᱢ",
        "ബിരിയാണി ᱥᱮᱛᱟ",
        "বাংলা ᱟᱢ ᱩᱱᱤ",
        "தமிழ் ᱟᱢ",
        "ශ්\u200dරී ලංකා ᱟᱢ",
        "کتاب ٹھیک ہے ᱟᱢ",
    ],
)
def test_a_script_beside_ol_chiki_reads_as_alone(text):
    plain = " ".join(w for w in text.split() if not unicodedata.name(w[0]).startswith("OL CHIKI"))
    assert set(skeleton(plain).split()) <= set(skeleton(text).split())


# ---- a Latin query finds the page --------------------------------------------------------------


@pytest.fixture
def santali(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", r)
    note(
        r,
        "notes/dag.md",
        'title: "ᱫᱟᱜ ᱨᱮᱭᱟᱜ ᱠᱟᱛᱷᱟ"\n',
        "# ᱫᱟᱜ\n\nᱫᱟᱜ ᱵᱟᱲᱟᱭ ᱟᱨ ᱥᱮᱸᱜᱮᱞ ᱥᱟᱱᱛᱟᱲᱤ ᱜᱮ ᱠᱚ.",
    )
    note(r, "notes/bir.md", 'title: "ᱵᱤᱨ"\n', "# ᱵᱤᱨ\n\nᱵᱤᱨ ᱨᱮ ᱫᱟᱨᱮ ᱟᱨ ᱵᱟᱦᱟ.")
    note(r, "notes/dak.md", "title: Water\n", "# Water\n\nA glass of water.")
    return r


def _hits(root, query):
    v = Vault(root)
    return [h["id"] for h in semantic.recall(Index(v, Catalog.load(v)), query, None, hops=0)]


@pytest.mark.parametrize("query", ["dag", "dak", "DAK"])
def test_a_latin_santali_word_finds_the_ol_chiki_page(santali, query):
    assert "dag" in _hits(santali, query)


@pytest.mark.parametrize("query", ["santali", "santhali", "sengel"])
def test_a_latin_santali_word_in_the_body_finds_the_page(santali, query):
    assert _hits(santali, query)[:1] == ["dag"]


def test_an_ol_chiki_query_still_finds_its_page_and_not_the_other(santali):
    assert _hits(santali, "ᱵᱤᱨ")[:1] == ["bir"]
    assert "bir" not in _hits(santali, "ᱫᱟᱜ")


def test_a_meitei_an_ol_chiki_and_an_arabic_word_each_reach_their_own_reader():
    """Meitei Mayek (U+ABC0) and Ol Chiki (U+1C5A) both lie above the Brahmic blocks."""
    meitei, santali, arabic = (
        "\uabc3\uabc5\uabe4\uabc4\uabe8\uabd4",
        "\u1c65\u1c5f\u1c71\u1c5b\u1c5f\u1c72\u1c64",
        "\u0643\u062a\u0627\u0628",
    )
    text = f"{meitei} {santali} {arabic}"
    assert to_latin(text) == f"manipura santari santali {arabic}"
