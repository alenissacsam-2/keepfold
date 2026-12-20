"""The Sindhi (sd) and Kashmiri (ks) packs, in Perso-Arabic script, and their gate.

Both share their script with Urdu, Persian and Arabic, so, like Urdu and Persian, they act on a text
only when `langpack.engaged` says it is in the language: it holds a marker of the pack, or a letter
that only that language writes (`langpack.OWN_LETTERS`). Urdu, Persian and Arabic text must read
as it did before the packs: `langpack_arab_base.json` holds what `engaged` and `marked` gave for
every bench document and question then."""

import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from test_arabic_packs import ARABIC, PERSIAN, URDU

from keepfold import dates, langpack, translit
from keepfold.textnorm import WORD_RE
from keepfold.textnorm import normalize_for_search as nfs

BENCH = Path(__file__).parent / "fixtures" / "bench"
GOLDEN = Path(__file__).parent / "fixtures" / "langpack_arab_base.json"
TODAY = date(2026, 12, 18)  # a Friday
_D = timedelta(days=1)

SINDHI = [
    "منهنجو فزڪس نوٽ ڪٿي آهي",
    "ڪالهه مون ڇا ڏٺو",
    "ڪتاب ڏينهن ۾ ڏيو",
    "امتحان جو نتيجو ڪڏهن اچي ٿو",
    "ڊاڪٽر سان ملاقات ڪٿي آهي",
]
KASHMIRI = [
    "کٲشُر کتاب",
    "ییٚلہِ چھُ امتحان بۆموار",
    "کیاہ چھُ امتحان",
    "ژۄنٲ وۄلُر ڈل",
    "ٲز",
]


def words(text: str) -> list[str]:
    return WORD_RE.findall(nfs(text.lower()))


@pytest.mark.parametrize("line", SINDHI)
def test_a_sindhi_line_engages_sindhi_alone(line):
    assert langpack.engaged(words(line)) == {"sd"}


@pytest.mark.parametrize("line", KASHMIRI)
def test_a_kashmiri_line_engages_kashmiri_alone(line):
    assert langpack.engaged(words(line)) == {"ks"}


@pytest.mark.parametrize("line", [*URDU, *PERSIAN, *ARABIC])
def test_an_urdu_persian_or_arabic_line_engages_neither(line):
    assert not langpack.engaged(words(line)) & {"sd", "ks"}


def test_one_own_letter_is_enough_and_english_pays_nothing():
    assert langpack.engaged(["ٻار"]) == {"sd"}  # no marker, one Sindhi letter
    assert langpack.engaged(["ٲز"]) == {"ks"}
    assert langpack.engaged(["the", "exam", "is", "on", "friday"]) == frozenset()
    assert langpack.engaged(["امتحان"]) == frozenset()


def test_a_text_with_more_sindhi_letters_than_urdu_markers_is_sindhi_not_urdu():
    both = words("ڪتاب ڪڏهن ڏينهن کے")  # three Sindhi markers and letters, one Urdu marker
    assert langpack.engaged(both) == {"sd"}


def test_each_pack_holds_the_letters_translit_reads():
    assert set(langpack.OWN_LETTERS) == {"sd", "ks"}
    assert translit.SINDHI.pattern == f"[{langpack.OWN_LETTERS['sd']}]"
    assert translit.KASHMIRI.pattern == f"[{langpack.OWN_LETTERS['ks']}]"
    assert not set(langpack.OWN_LETTERS["sd"]) & set(langpack.OWN_LETTERS["ks"])
    assert langpack.index_fields()["@gate"]["letters"] == langpack.OWN_LETTERS


def rows(name):
    return [json.loads(line) for line in (BENCH / name).read_text("utf-8").splitlines() if line]


def test_every_older_bench_text_gets_the_packs_and_the_form_it_got_before():
    """`langpack_arab_base.json`: [engaged, marked] of every doc and question, before the packs."""
    base, bad = json.loads(GOLDEN.read_text("utf-8")), []

    def read(text):
        w = words(text)
        return [sorted(langpack.engaged(w)), langpack.marked(w)]

    docs = {d["id"]: d for d in rows("docs.jsonl")}
    for doc_id, want in base["docs"].items():
        if read(docs[doc_id]["title"] + " " + docs[doc_id].get("text", "")) != want:
            bad.append(doc_id)
    qs = {
        q["id"]: q for f in ("questions", "heldout", "negatives-5dec") for q in rows(f + ".jsonl")
    }
    for q_id, want in base["questions"].items():
        if read(qs[q_id]["q"]) != want:
            bad.append(q_id)
    assert not bad
    assert len(base["docs"]) == 863 and len(base["questions"]) == 900
    assert sum(1 for v in base["docs"].values() if v[0]) == 154  # the gated ones, as recorded


def bench_words(prefixes: tuple[str, ...]) -> set[str]:
    out = set()
    for d in rows("docs.jsonl"):
        if d["id"].split("-")[1] in prefixes:
            out |= set(words(d["title"] + " " + d.get("text", "")))
    for f in ("questions", "heldout", "negatives-5dec"):
        for q in rows(f + ".jsonl"):
            if q["id"].split("-")[1] in prefixes:
                out |= set(words(q["q"]))
    return out


@pytest.mark.parametrize("code", ["sd", "ks"])
def test_no_marker_is_a_word_urdu_persian_or_arabic_text_or_another_pack_uses(code):
    marks = {nfs(w.casefold()) for w in langpack.load(code)["markers"]}
    others = {
        nfs(w.casefold()) for c, ws in langpack.per_pack("markers").items() if c != code for w in ws
    }
    assert not marks & others
    assert not marks & bench_words(("ur", "fa", "ar", "hi", "en"))
    assert not marks & {nfs(w.casefold()) for w in langpack.load("ur")["stopwords"]["script"]}


@pytest.mark.parametrize("code", ["sd", "ks"])
def test_the_pack_is_a_machine_draft_in_arabic_script_with_cldr_dates(code):
    pack = langpack.load(code)
    meta = pack["@meta"]
    assert meta["status"] == "machine draft" and meta["reviewed"] == []
    assert meta["scripts"] == ["Arab"] and meta["sources"]["cldr"] == "49.0.0"
    assert pack["script"]["ranges"] == ["0600-06FF"]
    assert len(pack["dates"]["weekdays"]) == 7 and len(pack["dates"]["months"]) == 12
    assert pack["digits"] == ("٠١٢٣٤٥٦٧٨٩" if code == "sd" else "۰۱۲۳۴۵۶۷۸۹")
    assert code in langpack.arab_codes()


def test_typed_drops_kashmiris_marks_as_the_search_does():
    assert nfs("ژٔندرٕروار") in langpack.typed("ژٔندرٕروار")
    assert langpack.typed("kyunke") == ("kyunke",)


# ---- dates --------------------------------------------------------------------------------------
def span(d: date) -> tuple[date, date]:
    return d, d


def test_sindhi_reads_its_weekdays_months_and_relative_days():
    d = langpack.load("sd")["dates"]
    assert dates.when("ڪالهه ڪتاب", TODAY) == span(TODAY - _D)
    assert dates.when("سڀاڻي ڪتاب", TODAY) == span(TODAY + _D)
    assert dates.when("اڄ ڪتاب", TODAY) == span(TODAY)
    assert dates.when("3 ڏينهن پهرين ڪتاب", TODAY) == (TODAY - 4 * _D, TODAY - 2 * _D)
    assert dates.when("پوئين هفتي ڪتاب", TODAY) == (date(2026, 12, 7), date(2026, 12, 13))
    assert dates.when(f"{d['months'][9]} 2025 ڪتاب", TODAY) == (
        date(2025, 10, 1),
        date(2025, 10, 31),
    )
    assert dates.when(f"{d['last'][0]} {d['weekdays'][0]} ڪتاب", TODAY) == span(date(2026, 12, 14))
    assert dates.when(d["weekdays"][4], TODAY) is None  # a bare weekday is no date


def test_sindhi_months_read_as_typed_with_arabic_or_persian_yeh():
    assert dates.when("جنوري 2025 ڪتاب", TODAY) == (date(2025, 1, 1), date(2025, 1, 31))
    assert dates.when("جنوری 2025 ڪتاب", TODAY) == (date(2025, 1, 1), date(2025, 1, 31))


def test_kashmiri_reads_its_months_with_and_without_marks():
    for month in ("اکتوٗبر", "اکتوبر"):
        assert dates.when(f"{month} 2025 کٲشُر", TODAY) == (date(2025, 10, 1), date(2025, 10, 31))
    assert dates.when("راتھ", TODAY) == span(TODAY - _D)
    assert dates.when("پگاہ", TODAY) == span(TODAY + _D)
    assert dates.when("پٔتِم ہفتہ", TODAY) == (date(2026, 12, 7), date(2026, 12, 13))
    assert dates.when("پتم ہفتہ", TODAY) == (date(2026, 12, 7), date(2026, 12, 13))
    assert dates.when("یٕہ ہفتہ کٲشُر", TODAY) == (date(2026, 12, 14), TODAY)


def test_urdu_and_persian_dates_read_as_before():
    assert dates.when("گزشتہ کل", TODAY) == span(TODAY - _D)
    assert dates.when("دیروز", TODAY) == span(TODAY - _D)
    assert dates.when("اس ہفتے", TODAY) == (date(2026, 12, 14), TODAY)
    assert dates.when("اکتوبر ۲۰۲۵ میں", TODAY) == (date(2025, 10, 1), date(2025, 10, 31))


# ---- the pack lists -----------------------------------------------------------------------------
def test_pack_sizes_are_what_the_report_says():
    sizes = {
        code: {
            "markers": len(langpack.load(code)["markers"]),
            "stopwords": len(langpack.load(code)["stopwords"]["script"]),
            "frames": len(langpack.load(code).get("frames", {}).get("script", ())),
            "negators": len(langpack.load(code)["negators"]),
            "watch": len(langpack.load(code).get("watch", ())),
        }
        for code in ("sd", "ks")
    }
    assert sizes["sd"] == {"markers": 35, "stopwords": 67, "frames": 5, "negators": 5, "watch": 4}
    assert sizes["ks"] == {"markers": 12, "stopwords": 14, "frames": 0, "negators": 1, "watch": 0}


def test_every_pack_word_is_in_arabic_script():
    letters = re.compile(r"^[\u0600-\u06ff\u200c ]+$")
    for code in ("sd", "ks"):
        for field in ("markers", "negators", "watch"):
            for w in langpack.load(code).get(field, ()):
                assert letters.match(w), (code, field, w)
        for w in langpack.load(code)["stopwords"]["script"]:
            assert letters.match(w), (code, w)
