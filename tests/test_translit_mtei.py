"""Meitei Mayek (Manipuri) in Latin letters, and the phonetic arm that follows from it: every letter
and sign of the two blocks, 43 real Manipuri words against their usual Latin spelling, a Latin
query that finds a Meitei Mayek note, and the pages of every other script unchanged."""

import hashlib
import json
import unicodedata
from pathlib import Path

import pytest
from conftest import note
from test_phonetic_search import index, root  # noqa: F401  (the `root` fixture)

from keepfold import semantic, translit
from keepfold.textnorm import normalize_for_search as nfs

pytestmark = pytest.mark.usefixtures("home")
BENCH = Path(__file__).parent / "fixtures" / "bench"
GOLDEN = Path(__file__).parent / "fixtures" / "translit_base.json"


def letter(name: str) -> str:
    return unicodedata.lookup(f"MEETEI MAYEK {name}")


def latin(text: str) -> str:
    return translit.to_latin(text)


def sk(text: str) -> str:
    return translit.skeleton(nfs(text))


# ---- every letter and sign --------------------------------------------------------------------
# Letter names are Unicode's; the values are the Meitei script article of Wikipedia and
# Wiktionary's Module:Mtei-translit (aspirates kh th ph gh bh dh jh; its c is ch here).
LONSUM = {
    "KOK": "k",
    "LAI": "l",
    "MIT": "m",
    "PA": "p",
    "NA": "n",
    "TIL": "t",
    "NGOU": "ng",
    "I": "i",
}
SIGNS = {
    "ONAP": "o",
    "INAP": "i",
    "ANAP": "aa",
    "YENAP": "e",
    "SOUNAP": "ou",
    "UNAP": "u",
    "CHEINAP": "ei",
    "NUNG": "ang",
    "II": "ii",
    "UU": "uu",
    "AAI": "aai",
    "AU": "au",
    "AAU": "au",
}
CONS = dict(
    w.split("=")
    for w in (
        "KOK=k SAM=s LAI=l MIT=m PA=p NA=n CHIL=ch TIL=t KHOU=kh NGOU=ng THOU=th WAI=w "
        "YANG=y HUK=h PHAM=ph GOK=g JHAM=jh RAI=r BA=b JIL=j DIL=d GHOU=gh DHOU=dh BHAM=bh "
        "CHA=ch NYA=ny TTA=t TTHA=th DDA=d DDHA=dh NNA=n SHA=sh SSA=sh"
    ).split()
)


@pytest.mark.parametrize("name, reading", CONS.items())
def test_a_consonant_letter_reads_its_sound_and_an_inherent_a(name, reading):
    assert latin(letter(f"LETTER {name}")) == reading + "a"


@pytest.mark.parametrize("name, reading", LONSUM.items())
def test_a_lonsum_letter_reads_its_sound_alone(name, reading):
    assert latin(letter(f"LETTER {name} LONSUM")) == reading


@pytest.mark.parametrize("name, reading", SIGNS.items())
def test_a_vowel_sign_takes_the_place_of_the_inherent_a(name, reading):
    assert latin(letter("LETTER KOK") + letter(f"VOWEL SIGN {name}")) == "k" + reading


@pytest.mark.parametrize(
    "word, want",
    [
        ("LETTER ATIYA", "a"),  # atiya carries a bare vowel
        ("LETTER UN", "u"),
        ("LETTER I", "i"),
        ("LETTER E", "e"),
        ("LETTER O", "o"),
    ],
)
def test_a_vowel_letter_reads_its_vowel(word, want):
    assert latin(letter(word)) == want


def test_atiya_with_a_sign_is_that_vowel_alone():
    atiya = letter("LETTER ATIYA")
    assert latin(atiya + letter("VOWEL SIGN ONAP")) == "o"
    assert latin(atiya + letter("VOWEL SIGN CHEINAP")) == "ei"


def test_the_apun_iyek_kills_the_inherent_a_of_the_letter_before_it():
    kok, wai, virama = letter("LETTER KOK"), letter("LETTER WAI"), letter("APUN IYEK")
    assert latin(kok + virama + wai + letter("VOWEL SIGN ANAP")) == "kwaa"
    assert latin(letter("VIRAMA")).strip() == ""  # the extension's own, alone, reads nothing


def test_the_extension_visarga_follows_the_vowel():
    kaa = letter("LETTER KOK") + letter("VOWEL SIGN ANAP")
    assert latin(kaa + letter("VOWEL SIGN VISARGA")) == "kaah"


def test_the_marks_that_read_nothing_leave_the_word_alone():
    kok = letter("LETTER KOK")
    for name in ("LUM IYEK", "ANJI", "SYLLABLE REPETITION MARK", "WORD REPETITION MARK"):
        assert latin(kok + letter(name)) == "ka"


def test_every_assigned_letter_and_sign_of_both_blocks_is_tested_above():
    """No letter of the two blocks is left out of this file's tables, and each is part of a word."""
    named = {
        *(f"LETTER {n}" for n in CONS),
        *(f"LETTER {n} LONSUM" for n in LONSUM),
        *(f"VOWEL SIGN {n}" for n in SIGNS),
        *("LETTER ATIYA", "LETTER UN", "LETTER I", "LETTER E", "LETTER O", "VOWEL SIGN VISARGA"),
        *("APUN IYEK", "VIRAMA", "LUM IYEK", "ANJI"),
        *("SYLLABLE REPETITION MARK", "WORD REPETITION MARK"),
    }
    for c in [*range(0xAAE0, 0xAAF7), *range(0xABC0, 0xABEE)]:
        name = unicodedata.name(chr(c), "")
        if name and unicodedata.category(chr(c))[0] in "LM":
            assert name.removeprefix("MEETEI MAYEK ") in named, name
            assert translit.INDIC.search(chr(c)), name


def test_punctuation_digits_and_unassigned_points_are_no_part_of_a_word():
    kok = letter("LETTER KOK")
    for stray in ("\uabeb", "\uaaf0", "\uaaf1", "\uabf5", "\uabee", "\uabff"):
        assert translit.INDIC.search(stray) is None, hex(ord(stray))
        assert translit._words(kok + stray + kok) == [kok, kok]


# ---- real words ---------------------------------------------------------------------------------
# (Meitei Mayek, the usual Latin spelling). The Latin spellings: Wikivoyage's Manipuri phrasebook
# (the lay "Nga-see", "Ha-yeng": its hyphens and its doubled aa, ee, oo dropped), Wiktionary's
# Module:Mtei-translit output for each entry (Manipur, Imphal, Meitei, the glosses in the
# comments, its ā read as a and its ṃ for the nung as ng) and Wikipedia's Meitei script
# article. Each Meitei Mayek spelling is a Wiktionary title or a Wikivoyage or Wikipedia one.
WORDS = [
    ("ꯉꯁꯤ", "ngasi"),  # today
    ("ꯉꯔꯥꯡ", "ngarang"),  # yesterday
    ("ꯍꯌꯦꯡ", "hayeng"),  # tomorrow
    ("ꯍꯧꯖꯤꯛ", "houjik"),  # now
    ("ꯃꯃꯥꯡ", "mamang"),  # before
    ("ꯑꯌꯨꯛ", "ayuk"),  # morning
    ("ꯅꯨꯡꯊꯤꯜ", "nungthil"),  # afternoon
    ("ꯑꯍꯤꯡ", "ahing"),  # night
    ("ꯆꯌꯣꯜ", "chayol"),  # week
    ("ꯆꯍꯤ", "chahi"),  # year
    ("ꯀꯔꯤ", "kari"),  # what
    ("ꯀꯗꯥꯢꯗ", "kadaida"),  # where, "at what place"
    ("ꯀꯌꯥ", "kaya"),  # how many
    ("ꯃꯇꯧ", "matou"),  # how
    ("ꯍꯣꯢ", "hoi"),  # yes
    ("ꯅꯠꯇꯦ", "natte"),  # not, no
    ("ꯃꯇꯝ", "matam"),  # time
    ("ꯀꯔꯝꯅ", "karamna"),  # how, why
    ("ꯏꯝꯐꯥꯜ", "imphal"),
    ("ꯃꯩꯇꯩ", "meitei"),
    ("ꯅꯣꯡꯃꯥꯏꯖꯤꯡ", "nongmaijing"),  # Sunday
    ("ꯅꯤꯡꯊꯧꯀꯥꯕ", "ningthoukaba"),  # Monday
    ("ꯂꯩꯕꯥꯛꯄꯣꯛꯄ", "leibakpokpa"),  # Tuesday
    ("ꯌꯨꯝꯁꯀꯩꯁ", "yumsakeisa"),  # Wednesday
    ("ꯁꯒꯣꯜꯁꯦꯟ", "sagolsen"),  # Thursday
    ("ꯏꯔꯥꯢ", "eerai"),  # Friday, "Ee-rai"
    ("ꯊꯥꯡꯖ", "thangja"),  # Saturday
    ("ꯑꯃꯁꯨꯡ", "amasung"),  # and
    ("ꯑꯗꯨ", "adu"),  # that
    ("ꯑꯁꯤ", "asi"),  # this
    ("ꯀꯅꯥ", "kana"),  # who
    ("ꯀꯗꯥꯏ", "kadai"),  # where
    ("ꯃꯃꯥ", "mama"),  # mother
    ("ꯃꯄꯥ", "mapa"),  # father
    ("ꯃꯅꯤꯄꯨꯔꯤ", "manipuri"),
    ("ꯃꯅꯤꯄꯨꯔ", "manipur"),
    ("ꯀꯪꯂꯥ", "kangla"),  # the palace in Imphal; Wiktionary's kaṃlā
    ("ꯂꯥꯏꯔꯦꯝꯕꯤ", "lairembi"),  # a goddess
    ("ꯁꯟ", "san"),  # cow
    ("ꯃꯔꯝ", "maram"),  # reason
    ("ꯃꯌꯥꯝ", "mayam"),  # public, a group of people
    ("ꯂꯩꯕꯥꯛ", "leibak"),  # country, soil
    ("ꯀꯤꯍꯣꯝ", "kihom"),  # pineapple
]


@pytest.mark.parametrize("script, typed", WORDS)
def test_a_manipuri_word_and_its_latin_spelling_share_a_skeleton(script, typed):
    assert sk(script) == sk(typed)


def test_the_word_list_is_43_distinct_words():
    assert len(WORDS) == len({s for s, _ in WORDS}) == 43


@pytest.mark.parametrize(
    "a, b",
    [("ꯃꯃꯥ", "ꯃꯄꯥ"), ("ꯑꯁꯤ", "ꯑꯗꯨ"), ("ꯃꯅꯤꯄꯨꯔ", "ꯃꯅꯤꯄꯨꯔꯤ"), ("ꯀꯅꯥ", "ꯀꯔꯤ"), ("ꯁꯟ", "ꯁꯒꯣꯜ")],
)
def test_different_manipuri_words_keep_different_skeletons(a, b):
    assert sk(a) != sk(b)


@pytest.mark.parametrize("script", ["ꯁꯟ", "ꯃꯃꯥ", "ꯀꯅꯥ", "ꯑꯁꯤ"])  # san, mama, kan, asi: 3 letters
def test_a_short_manipuri_skeleton_is_left_out_of_the_sound_column(script):
    assert translit._skeleton(script) == ""
    assert translit.columns("", script)[1] == ""


def test_a_manipuri_skeleton_of_five_letters_is_kept():
    assert translit._skeleton("ꯃꯔꯝ") == "maram"  # reason
    assert translit.columns("", "ꯃꯔꯝ")[1] == "maram"


def test_a_manipuri_phrase_reads_word_by_word_and_keeps_other_text():
    assert latin("ꯉꯁꯤ ꯃꯅꯤꯄꯨꯔ꯫ notes") == "ngasi manipura꯫ notes"
    assert latin(latin("ꯉꯁꯤ ꯃꯅꯤꯄꯨꯔ")) == latin("ꯉꯁꯤ ꯃꯅꯤꯄꯨꯔ")


def test_meitei_digits_fold_to_ascii_before_they_get_here():
    assert nfs("\uabf2\uabf0\uabf2\uabf6") == "2026"


def test_a_page_in_meitei_mayek_gets_phon_rows_and_no_urdu_keys():
    names, body, latin_col, words = translit.columns(nfs("ꯃꯅꯤꯄꯨꯔ trip"), nfs("ꯏꯝꯐꯥꯜ ꯉꯁꯤ plan"))
    assert names.split() == ["manipur"] and body.split() == ["imfal", "ngasi"]
    assert latin_col.split() == ["trip"] and words.split() == ["plan"]


def test_a_page_in_meitei_mayek_and_hindi_reads_both():
    names, *_ = translit.columns(nfs("भारत ꯃꯅꯤꯄꯨꯔ"), "")
    assert names.split() == ["barat", "manipur"]


# ---- a Latin query finds a Meitei Mayek note ----------------------------------------------------
@pytest.fixture
def manipuri(root):  # noqa: F811
    note(
        root,
        "notes/imphal.md",
        'title: "ꯏꯝꯐꯥꯜ ꯃꯅꯤꯄꯨꯔ"\n',
        "# ꯏꯝꯐꯥꯜ ꯃꯅꯤꯄꯨꯔ\n\nꯉꯁꯤ ꯀꯪꯂꯥꯗꯥ ꯆꯌꯣꯜ ꯑꯃꯗꯥ ꯆꯠꯀꯅꯤ꯫",
    )
    note(root, "notes/imphal-trip.md", "title: Imphal trip\n", "# Imphal trip\n\nA bus ride.")
    return root


@pytest.mark.parametrize(
    "query, want",
    [
        ("manipur", ["imphal"]),
        ("kangla", ["imphal"]),
        ("ngasi chayol", ["imphal"]),
        ("ꯀꯪꯂꯥ", ["imphal"]),
        ("ꯃꯅꯤꯄꯨꯔ", ["imphal"]),
    ],
)
def test_a_latin_or_meitei_query_finds_the_meitei_mayek_note(manipuri, query, want):
    assert list(semantic._phonetic(index(manipuri), query)) == want


def test_a_meitei_mayek_query_finds_a_latin_title_by_sound(manipuri):
    assert "imphal-trip" in semantic._phonetic(index(manipuri), "ꯏꯝꯐꯥꯜ")


def test_a_latin_word_that_is_no_manipuri_word_finds_nothing(manipuri):
    assert semantic._phonetic(index(manipuri), "docker") == {}


# ---- every other script is read as before ------------------------------------------------------
def digest(x) -> str:
    return hashlib.sha1(json.dumps(x, ensure_ascii=False).encode()).hexdigest()[:16]


def rows(name: str) -> list[dict]:
    return [json.loads(x) for x in (BENCH / name).read_text("utf-8").splitlines() if x.strip()]


def test_the_phonetic_rows_of_every_older_bench_doc_are_what_they_were():
    """`translit_base.json` holds the hash of `columns` of each bench doc and of `skeleton` of each
    bench question that is neither Manipuri nor Santali, taken on 918ab53b (the code before the
    Meitei Mayek and Ol Chiki readers)."""
    base, bad = json.loads(GOLDEN.read_text("utf-8")), []
    docs = {d["id"]: d for d in rows("docs.jsonl")}
    for doc_id, want in base["docs"].items():
        d = docs[doc_id]
        if digest(translit.columns(nfs(d["title"]), nfs(d.get("text", "")))) != want:
            bad.append(doc_id)
    qs = {
        q["id"]: q for f in ("questions", "heldout", "negatives-5dec") for q in rows(f + ".jsonl")
    }
    for q_id, want in base["questions"].items():
        if digest(translit.skeleton(nfs(qs[q_id]["q"]))) != want:
            bad.append(q_id)
    assert len(base["docs"]) == 863 and len(base["questions"]) == 900
    assert not bad, bad[:10]
