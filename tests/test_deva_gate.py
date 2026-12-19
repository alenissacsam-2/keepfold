"""The Devanagari marker gate: the packs of Bhojpuri, Maithili and Konkani (`langpack.DEVA_GATED`)
act only on a text that holds one of their markers, so no Hindi, Marathi or Nepali text reads
them. A marker must be a word those three do not use. The Hindi, Marathi and Nepali words are
read from the bench documents and questions, the lines of `fixtures/deva_base.json`, the Marathi
and Nepali packs and the readers' own word lists; a word that none of them holds is no proof that
Hindi lacks it, so the markers are also words of a spelling or ending the three do not use."""

import json
import re
from pathlib import Path

import pytest

from keepfold import cascade, langpack
from keepfold.semantic import query_words
from keepfold.textnorm import WORD_RE, normalize_for_search

FIXTURES = Path(__file__).parent / "fixtures"
GATED = sorted(langpack.deva_codes())
OWN = re.compile(
    r"^[nc]-(?:hi|mr|ne)-"
)  # a Hindi, Marathi or Nepali bench document (n-hi-bho-01 too)


def _words(text: str) -> set[str]:
    return set(WORD_RE.findall(normalize_for_search(text.lower())))


def hmn_words() -> set[str]:
    """Every word of the Hindi, Marathi and Nepali text this repo holds, as the query side
    normalises it."""
    out: set[str] = set()
    bench = FIXTURES / "bench"
    for line in (bench / "docs.jsonl").read_text("utf-8").splitlines():
        row = json.loads(line)
        if OWN.match(row["id"]):
            out |= _words(row["title"] + " " + row["text"])
    for name in ("questions.jsonl", "heldout.jsonl", "negatives-5dec.jsonl"):
        for line in (bench / name).read_text("utf-8").splitlines():
            row = json.loads(line)
            if row.get("lang") in ("hi", "mr", "ne") and row.get("script") != "roman":
                out |= _words(row["q"])
    lines = json.loads((FIXTURES / "deva_base.json").read_text("utf-8"))["lines"]
    for group in ("hi", "mr", "ne"):
        for line in lines[group]:
            out |= _words(line)
    for code in ("mr", "ne"):
        pack = langpack.load(code)
        for field in ("stopwords", "frames", "dates", "negators", "watch", "markers"):
            got = pack.get(field, [])
            for ws in got.values() if isinstance(got, dict) else [got]:
                for w in ws:
                    out |= _words(w.replace("{n}", ""))
    out |= {normalize_for_search(w) for w in query_words.QUESTION_WORDS}
    out |= {normalize_for_search(w) for w in cascade._STOP}
    return {w for w in out if not w.isascii()}


def _marker_forms(code: str) -> set[str]:
    return {normalize_for_search(m.casefold()) for m in langpack.load(code)["markers"]}


def test_the_word_list_is_large_enough_to_mean_something():
    assert len(hmn_words()) > 1200


@pytest.mark.parametrize("code", GATED)
def test_no_marker_is_a_hindi_marathi_or_nepali_word(code):
    assert not _marker_forms(code) & hmn_words()


def test_no_marker_belongs_to_two_packs():
    """A marker two packs hold names neither (`langpack.marker_forms`), so a shared one is lost."""
    every = [
        m for c in langpack.codes() if c in GATED or c in ("mr", "ne") for m in _marker_forms(c)
    ]
    assert len(every) == len(set(every))


@pytest.mark.parametrize("code", GATED)
def test_every_marker_alone_engages_its_pack_typed_either_way(code):
    """The gate is one marker (DEVA_MIN), as typed or as `normalize_for_search` leaves it (no
    nukta, no joiners)."""
    assert langpack.DEVA_MIN == 1
    for marker in langpack.load(code)["markers"]:
        for typed in {marker, normalize_for_search(marker)}:
            assert langpack.engaged([typed, "पढ़ाई"]) == {code}, typed


@pytest.mark.parametrize("code", GATED)
def test_a_hindi_line_engages_no_pack(code):
    lines = json.loads((FIXTURES / "deva_base.json").read_text("utf-8"))["lines"]["hi"]
    assert not any(langpack.engaged(WORD_RE.findall(line.lower())) for line in lines)


@pytest.mark.parametrize("code", GATED)
def test_a_stopword_leaves_a_query_only_where_the_pack_is_engaged(code):
    pack = langpack.load(code)
    own = [
        w
        for w in pack["stopwords"]["script"]
        if normalize_for_search(w) not in query_words._DROP and w not in pack["markers"]
    ]
    assert own, "the pack has a stopword that no other pack or Hindi list holds"
    word, mark = own[0], pack["markers"][0]
    topic = normalize_for_search("पढ़ाई")
    assert query_words._words(f"{word} पढ़ाई") == [normalize_for_search(word), topic]  # no marker
    assert query_words._words(f"{word} पढ़ाई {mark}") == [topic]


@pytest.mark.parametrize("code", GATED)
def test_a_marker_typed_without_its_nukta_engages_the_query_side_too(code):
    """`query_words` reads normalised words (no nukta): बाड़ू arrives as बाडू."""
    for marker in langpack.load(code)["markers"]:
        if "\u093c" in marker:
            assert langpack.engaged([normalize_for_search(marker)]) == {code}


@pytest.mark.skipif(len(GATED) < 2, reason="needs two gated packs")
def test_two_packs_in_one_text_leave_the_one_with_more_markers():
    one, two = (langpack.load(c)["markers"] for c in GATED[:2])
    assert langpack.engaged([one[0], two[0]]) == set(GATED[:2])  # a tie keeps both
    assert langpack.engaged([one[0], one[1], two[0]]) == {GATED[0]}


def test_marathi_and_nepali_are_not_gated():
    assert not {"mr", "ne"} & langpack.gated_codes()
    assert langpack.merged("stopwords", "script") >= set(langpack.load("mr")["stopwords"]["script"])


@pytest.mark.parametrize("code", GATED)
def test_the_gated_words_are_not_in_the_merged_lists(code):
    pack = langpack.load(code)
    own = set(pack["stopwords"]["script"]) - {
        w for c in ("mr", "ne") for w in langpack.load(c)["stopwords"]["script"]
    }
    assert not own & langpack.merged("stopwords", "script")
    assert own <= langpack.latin_words([code], "stopwords", "script")


def test_a_gated_devanagari_form_is_named_only_for_an_engaged_text():
    from keepfold import nli_model

    bho = langpack.load("bho")
    assert nli_model.form_of(f"{bho['markers'][0]} पढ़ाई") == "bho-deva"
    mr = langpack.load("mr")["markers"][0]
    assert nli_model.form_of(f"{mr} पढ़ाई") == "mr-deva"


def test_the_gate_is_hashed_into_the_index_fields():
    gate = langpack.index_fields()["@gate"]
    assert gate["deva"] == [1, *langpack.DEVA_GATED]
    assert all("markers" in langpack.index_fields()[c] for c in GATED)
