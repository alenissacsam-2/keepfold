"""Manipuri in Bengali script: the `mni` pack reads it as well as Meitei Mayek. Its Bengali-script
words are gated like the Devanagari packs' (`langpack.BENG_GATED`, one marker): the weekday names
and "ঙসি" are Manipuri's alone, but the month names and the function words overlap Bengali and
Assamese, so they act only on a text that holds a marker. The Meitei Mayek words stay read in
every text, as before."""

import json
import re
import unicodedata
from datetime import date
from pathlib import Path

import pytest

from keepfold import cascade, dates, langpack, nli_model
from keepfold.semantic import query_words
from keepfold.textnorm import WORD_RE, normalize_for_search

FIXTURES = Path(__file__).parent / "fixtures"
PACK = langpack.load("mni")
TODAY = date(2026, 12, 18)  # a Friday
BENGALI = re.compile("[\u0980-\u09ff\u200c]+")
MEITEI = re.compile("[\uaae0-\uaaf6\uabc0-\uabed\uabf0-\uabf9]")

# CLDR 49.0.0, `mni` (Bengali script), as NFC: the days Monday first, the Gregorian months
CLDR_DAYS = "নিংথৌকাবা লৈবাকপোকপা য়ুমশকৈশা শগোলশেন ইরাই থাংজ নোংমাইজিং".split()
CLDR_MONTHS = "জনুৱারী ফেব্রুৱারি মার্চ এপ্রিল মে জুন জুলাই ওগষ্ট সেপ্টেম্বর ওক্টোবর নভেম্বর ডিসেম্বর".split()
YESTERDAY, TODAY_WORD, TOMORROW, AND = "ঙরাং", "ঙসি", "হয়েং", "অমসুং"


def nfc(words):
    return [unicodedata.normalize("NFC", w) for w in words]


def beng_markers() -> list[str]:
    return [m for m in PACK["markers"] if BENGALI.fullmatch(m)]


def test_the_pack_names_both_scripts_and_keeps_every_meitei_word():
    assert PACK["@meta"]["scripts"] == ["Mtei", "Beng"]
    assert [m for m in PACK["markers"] if MEITEI.search(m)][:3] == ["ꯑꯃꯁꯨꯡ", "ꯅꯠꯇꯦ", "ꯃꯍꯥꯛ"]
    assert PACK["dates"]["weekdays"][0] == "ꯅꯤꯡꯊꯧꯀꯥꯕ" and PACK["dates"]["today"][0] == "ꯉꯁꯤ"


def test_the_bengali_words_are_the_cldr_ones():
    d = PACK["dates"]
    groups = [g.split() for g in d["weekdays_more"]]
    assert nfc(CLDR_DAYS) == [next(w for w in g if BENGALI.fullmatch(w)) for g in groups]
    months = [g.replace("\u200c", "").split() for g in d["months_more"]]
    assert [m[0] for m in months] == nfc(CLDR_MONTHS)
    assert nfc([YESTERDAY, TODAY_WORD, TOMORROW]) == [
        next(w for w in d[k] if BENGALI.fullmatch(w)) for k in ("yesterday", "today", "tomorrow")
    ]
    assert nfc([AND]) == [w for w in PACK["stopwords"]["script"] if BENGALI.fullmatch(w)]


def test_every_entry_is_wholly_meitei_mayek_or_wholly_bengali():
    """The gate reads a word by its script, so no entry may mix the two (a group of
    `weekdays_more` or `months_more` is several words: each one is checked)."""
    for field, value in PACK.items():
        if field in ("@meta", "script", "digits"):
            continue
        for part, ws in value.items() if isinstance(value, dict) else [(None, value)]:
            for entry in ws if part != "roman" else ():  # the Latin-letter words have no script
                for w in entry.split():
                    assert bool(MEITEI.search(w)) != bool(BENGALI.search(w)) or w == "{n}", w


def test_the_markers_are_in_no_bengali_or_assamese_pack_and_no_question_word():
    own = {unicodedata.normalize("NFC", m) for m in beng_markers()}
    assert len(own) >= 10
    held = set()
    for code in ("bn", "as"):
        pack = langpack.load(code)
        for field in ("stopwords", "frames", "dates", "negators", "watch", "markers"):
            got = pack.get(field, [])
            for ws in got.values() if isinstance(got, dict) else [got]:
                held |= {unicodedata.normalize("NFC", w) for w in ws}
                held |= {unicodedata.normalize("NFC", p) for w in ws for p in w.split()}
    held |= {unicodedata.normalize("NFC", w) for w in query_words.QUESTION_WORDS}
    held |= {unicodedata.normalize("NFC", w) for w in cascade._STOP}
    assert not own & held


def test_no_marker_is_a_word_of_the_bengali_or_assamese_bench_text():
    """The markers as the query side leaves them against every word of those documents and
    questions; a word the bench lacks proves little, so this is a floor, not the gate's proof."""
    seen: set[str] = set()
    bench = FIXTURES / "bench"
    for line in (bench / "docs.jsonl").read_text("utf-8").splitlines():
        row = json.loads(line)
        if re.match(r"^[nc]-(?:bn|as)-", row["id"]):
            seen |= set(WORD_RE.findall(normalize_for_search(row["title"] + " " + row["text"])))
    for name in ("questions.jsonl", "heldout.jsonl", "negatives-5dec.jsonl"):
        for line in (bench / name).read_text("utf-8").splitlines():
            row = json.loads(line)
            if row.get("lang") in ("bn", "as") and row.get("script") != "roman":
                seen |= set(WORD_RE.findall(normalize_for_search(row["q"])))
    assert len(seen) > 300
    assert not {normalize_for_search(m) for m in beng_markers()} & seen


def test_the_words_the_two_languages_share_are_never_markers():
    """করি, কনা, অসি, কয়া, মদু, ঐ: Bengali or Assamese words as well as Manipuri ones."""
    shared = nfc("করি কনা অসি কয়া মদু ঐ মসি অদু".split())
    assert not set(shared) & {unicodedata.normalize("NFC", m) for m in PACK["markers"]}
    for w in shared:
        assert langpack.engaged([w]) == frozenset()


def test_the_gate_names_the_pack_in_bengali_script():
    assert langpack.BENG_MIN == 1 and langpack.BENG_GATED == ("mni",)
    assert langpack.beng_codes() == {"mni"}
    assert "mni" in langpack.gated_codes() and "mni" in langpack.gated_script_codes()
    assert langpack.index_fields()["@gate"]["beng"] == [1, *langpack.BENG_GATED]


@pytest.mark.parametrize("marker", beng_markers())
def test_one_marker_engages_the_pack_as_typed_or_as_the_query_side_leaves_it(marker):
    for typed in {marker, normalize_for_search(marker)}:
        assert langpack.engaged([typed, "বিজ্ঞান"]) == {"mni"}, typed


def test_a_bengali_or_assamese_text_without_a_marker_is_no_manipuri_text():
    for line in ("আমি আজ বিজ্ঞান পড়ব মার্চ 2026", "মই আজি বিজ্ঞান পঢ়িম কৰি", "এপ্রিল ২০২৬ করি"):
        words = WORD_RE.findall(line.lower())
        assert langpack.engaged(words) == frozenset(), line
        assert langpack.marked(words) in (None, "bn-beng", "as-beng"), line


def test_a_manipuri_marker_makes_a_bengali_script_text_manipuri():
    words = WORD_RE.findall("নিংথৌকাবা বিজ্ঞান করি")
    assert langpack.marked(words) == "mni-beng" and langpack.engaged(words) == {"mni"}
    assert nli_model.form_of("নিংথৌকাবা বিজ্ঞান") == "mni-beng"


def test_a_meitei_mayek_text_is_read_in_every_text_as_before():
    assert langpack.engaged(["ꯑꯃꯁꯨꯡ", "ꯃꯁꯤ"]) == frozenset()
    assert langpack.marked(["ꯑꯃꯁꯨꯡ"]) == "mni-mtei"
    assert {"ꯑꯃꯁꯨꯡ", "ꯃꯁꯤ", "ꯃꯇꯧ"} <= langpack.merged("stopwords", "script")
    assert "ꯃꯇꯧ ꯀꯔꯝꯅ" in langpack.merged("frames", "script")
    assert langpack.merged("dates", "today") >= {"ꯉꯁꯤ"}
    assert query_words._words("ꯑꯃꯁꯨꯡ ꯃꯁꯤ ꯐꯤꯖꯤꯛꯁ") == ["ꯐꯤꯖꯤꯛꯁ"]
    assert dates.when("ꯉꯁꯤ", TODAY) == (TODAY, TODAY)
    assert dates.when("ꯖꯨꯟ 2025", TODAY) == (date(2025, 6, 1), date(2025, 6, 30))
    last = PACK["dates"]["last"][0]
    assert dates.when(f"{last} ꯅꯤꯡꯊꯧꯀꯥꯄ", TODAY) == (date(2026, 12, 14),) * 2


def test_the_bengali_words_are_not_in_the_lists_every_text_reads():
    beng = {w for w in langpack.load("mni")["stopwords"]["script"] if BENGALI.fullmatch(w)}
    assert beng and not beng & langpack.merged("stopwords", "script")
    assert beng <= langpack.latin_words(["mni"], "stopwords", "script")
    every = langpack.merged("dates", "today") | langpack.merged("dates", "yesterday")
    assert not {TODAY_WORD, YESTERDAY} & every
    assert {"ꯉꯁꯤ", "ꯉꯔꯥꯡ"} <= every
    assert "ꯃꯁꯤ" not in langpack.latin_words(["mni"], "stopwords", "script")  # read already


def test_the_dates_read_in_a_text_with_a_marker():
    assert dates.when(TODAY_WORD, TODAY) == (TODAY, TODAY)
    assert dates.when(f"{YESTERDAY} ফিজিক্স", TODAY) == (date(2026, 12, 17),) * 2
    assert dates.when(f"{TOMORROW} {AND} ফিজিক্স", TODAY) == (date(2026, 12, 19),) * 2
    assert dates.when(f"{CLDR_MONTHS[0]} 2026 {AND}", TODAY) == (
        date(2026, 1, 1),
        date(2026, 1, 31),
    )
    assert (
        dates.when(f"15 {CLDR_MONTHS[11]} 2025 {CLDR_DAYS[0]}", TODAY) == (date(2025, 12, 15),) * 2
    )
    assert dates.when(f"{CLDR_MONTHS[7]} 2025 {AND}", TODAY) == (
        date(2025, 8, 1),
        date(2025, 8, 31),
    )


def test_the_manipuri_months_are_read_only_in_a_text_with_a_marker():
    assert dates.when(f"{CLDR_MONTHS[0]} 2026", TODAY) is None  # nobody else writes it so
    assert dates.when(f"{CLDR_MONTHS[1]} 2026", TODAY) is None
    assert dates.when(f"{CLDR_MONTHS[7]} 2026", TODAY) is None
    # a Bengali month name reads as it did: the same range with or without a marker
    assert dates.when("এপ্রিল 2026", TODAY) == (date(2026, 4, 1), date(2026, 4, 30))
    assert dates.when(f"এপ্রিল 2026 {AND}", TODAY) == (date(2026, 4, 1), date(2026, 4, 30))


def test_the_stopword_leaves_a_query_in_manipuri_and_stays_in_no_other():
    assert query_words._words(f"বিজ্ঞান {AND} গণিত") == ["বিজ্ঞান", "গণিত"]
    assert query_words._words("ꯑꯃꯁꯨꯡ ꯃꯁꯤ") == ["ꯑꯃꯁꯨꯡ", "ꯃꯁꯤ"]  # nothing else is left
    assert AND in langpack.latin_words(["mni"], "stopwords", "script")


def test_the_gate_and_the_new_dates_key_reach_the_index_fields():
    fields = langpack.index_fields()
    assert "markers" in fields["mni"] and fields["@gate"]["beng"][0] == langpack.BENG_MIN
    assert fields["mni"]["dates"]["weekdays_more"] == PACK["dates"]["weekdays_more"]
