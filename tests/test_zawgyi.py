"""Zawgyi: the detector and the converter agree with google/myanmar-tools' own vectors and text
pairs (tests/fixtures/zawgyi, Apache-2.0, see its NOTICE.txt), and the index finds a Zawgyi note
by its Unicode query. The Burmese here is not native-checked."""

import re

import pytest
from conftest import FIXTURES, note
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import index_cols, zawgyi
from keepfold.catalog import Catalog
from keepfold.index import Index, fts_query
from keepfold.textnorm import normalize_for_search
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ZAWGYI_FIXTURES = FIXTURES / "zawgyi"


def fixture(name: str) -> str:
    return (ZAWGYI_FIXTURES / name).read_text("utf-8")


def body_lines(name: str, count: int) -> list[str]:
    """The first `count` lines of a vendor text that are not its `# ...` header."""
    return [ln for ln in fixture(name).splitlines() if ln and not ln.startswith("#")][:count]


MMGOV_Z = fixture("mmgov_zawgyi_src.txt")
MMGOV_U = fixture("mmgov_unicode_out.txt")
# a Zawgyi note and the Unicode word a student would type to find it
ZAWGYI_BODY = "\n".join(body_lines("mmgov_zawgyi_src.txt", 6))
UNICODE_BODY = "\n".join(body_lines("mmgov_unicode_out.txt", 6))
WORD = max(UNICODE_BODY.split(), key=len)
# Shan and Mon in Unicode share the Myanmar block; they are not Zawgyi
SHAN = "ၵႂၢမ်းတႆး ၼႂ်းၶေႃႈ ၶႅၼ်ႈ ၸႆးသႅင်ႇ"
MON = "ဘာသာမန် ကိစ္စမန် ပရံၚ်မန်"


# ---- the detector ------------------------------------------------------------------------


def test_the_detector_gives_the_vendors_probabilities():
    rows = [ln.split("\t", 1) for ln in fixture("compatibility.tsv").splitlines() if ln]
    assert len(rows) > 10
    for expected, text in rows:
        got = zawgyi.probability(text)
        if expected == "-Infinity":
            assert got is None, text
        else:
            assert got == pytest.approx(float(expected), abs=1e-6), text


def test_text_with_no_myanmar_letter_is_not_judged_and_never_loads_the_model():
    zawgyi._model.cache_clear()
    assert zawgyi.probability("plain English, digits 520") is None
    text = "no Burmese here"
    assert zawgyi.to_unicode(text) is text and zawgyi.maybe_unicode(text) is text
    assert zawgyi._model.cache_info().currsize == 0


def test_a_zawgyi_text_is_flagged_and_its_unicode_is_not():
    assert zawgyi.is_zawgyi(MMGOV_Z) and not zawgyi.is_zawgyi(MMGOV_U)
    assert zawgyi.is_zawgyi(ZAWGYI_BODY) and not zawgyi.is_zawgyi(UNICODE_BODY)


@pytest.mark.parametrize("text", [SHAN, MON, SHAN * 8 + MON * 8])
def test_shan_and_mon_unicode_is_not_flagged(text):
    assert not zawgyi.is_zawgyi(text)


# ---- the converter -----------------------------------------------------------------------


def test_the_converter_matches_the_vendors_government_text_byte_for_byte():
    assert zawgyi.to_unicode(MMGOV_Z) == MMGOV_U


def test_the_converter_matches_the_vendors_udhr_text_up_to_the_order_of_marks():
    # The pair is Unicode -> Zawgyi -> (here) Unicode: the vendor's Unicode source writes some
    # marks of a syllable in a non-canonical order, which its Zawgyi cannot keep, and one syllable
    # (ြ with ှ) comes back in the other of its two readings. Neither is a converter fault.
    def canon(text: str) -> str:
        marks = re.compile("[\u1036\u1037\u103a-\u103e]+")
        return marks.sub(lambda m: "".join(sorted(m[0])), text)

    got = zawgyi.to_unicode(fixture("udhr_mya_zawgyi_out.txt")).replace("မြှဖစ်", "မှဖြစ်")
    assert canon(got) == canon(fixture("udhr_mya_unicode_src.txt"))


def test_the_converter_only_ever_runs_on_text_the_detector_flagged():
    # Zawgyi and Unicode share code points, so to_unicode on Unicode text corrupts it: that is
    # why maybe_unicode asks the detector first, and why it is stable
    assert zawgyi.to_unicode(MMGOV_U) != MMGOV_U
    assert zawgyi.maybe_unicode(MMGOV_U) == MMGOV_U
    once = zawgyi.maybe_unicode(MMGOV_Z)
    assert once == MMGOV_U and zawgyi.maybe_unicode(once) == once


# ---- the index ---------------------------------------------------------------------------


def test_a_unicode_note_is_indexed_as_written():
    cols, _ = index_cols.search_cols(("မြန်မာ", "", ""), ["မြန်မာ"], UNICODE_BODY)
    assert cols[3] == normalize_for_search(UNICODE_BODY)


def test_a_zawgyi_note_is_indexed_as_its_unicode_and_a_short_one_is_left_alone():
    cols, _ = index_cols.search_cols(("", "", ""), [], ZAWGYI_BODY)
    assert cols[3] == normalize_for_search(UNICODE_BODY)
    short = "မြန်မာ"
    assert index_cols.search_cols((short, "", ""), [], "")[0][0] == normalize_for_search(short)


def test_a_note_with_no_unspaced_run_is_never_scored(monkeypatch):
    # the gate in search_cols: English and other spaced-script text pay no detector pass
    monkeypatch.setattr(zawgyi, "is_zawgyi", lambda text: pytest.fail("scored"))
    index_cols.search_cols(("Title", "", "summary"), ["Head"], "plain English body")


def finds(root, query):
    v = Vault(root)
    return [h["id"] for h in Index(v, Catalog.load(v)).find(query)]


def test_a_zawgyi_note_is_found_by_its_unicode_word_and_by_a_zawgyi_line(root):
    note(root, "notes/zg.md", "title: Pasted\n", f"# Pasted\n\n{ZAWGYI_BODY}")
    note(root, "notes/uni.md", "title: Typed\n", "# Typed\n\nNothing about it.")
    assert finds(root, WORD) == ["zg"]
    line = ZAWGYI_BODY.splitlines()[0]  # long enough to be judged on its own
    assert zawgyi.is_zawgyi(line) and finds(root, line) == ["zg"]


def test_the_note_file_keeps_the_zawgyi_the_learner_wrote(root):
    path = note(root, "notes/zg.md", "title: Pasted\n", f"# Pasted\n\n{ZAWGYI_BODY}")
    finds(root, WORD)
    assert ZAWGYI_BODY in path.read_text("utf-8")


def test_a_zawgyi_query_is_converted_and_a_unicode_one_is_not():
    assert fts_query(MMGOV_Z) == fts_query(MMGOV_U)
    assert fts_query(WORD) == fts_query(normalize_for_search(WORD))


def reference_to_unicode(text: str) -> str:
    """The converter as the vendor's loop reads, one rule at a time with no skipping: the
    reference the quick `zawgyi.to_unicode` must match for every input."""
    for phase in zawgyi._phases():
        out: list[str] = []
        pos, at_start = 0, True
        while pos < len(text):
            found, last = False, -1
            while pos < len(text):
                for i, rule in enumerate(phase):
                    if i <= last or (rule.start_only and not at_start):
                        continue
                    if rule.first.match(text[pos]) and (m := rule.pattern.match(text, pos)):
                        break
                else:
                    break
                found, last = True, i
                if rule.revisit:
                    text = text[:pos] + m.expand(rule.repl) + text[m.end() :]
                else:
                    out.append(m.expand(rule.repl))
                    pos = m.end()
            if not found:
                out.append(text[pos])
                pos += 1
            at_start = False
        text = "".join(out)
    return text


SOUP = st.text(
    alphabet=st.one_of(
        st.characters(min_codepoint=0x1000, max_codepoint=0x109F),
        st.sampled_from(" a\u200b\u1040\u1044\u1031\u103b\u103c\u1039"),
    ),
    max_size=40,
)


@settings(max_examples=500, deadline=None)
@given(SOUP)
def test_to_unicode_matches_the_plain_vendor_loop(text):
    assert zawgyi.to_unicode(text) == (
        reference_to_unicode(text) if zawgyi._has_myanmar(text) else text
    )
