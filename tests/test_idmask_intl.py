"""Pakistan CNIC, Indonesian NIK and Bangladesh NID numbers hidden from cloud AI apps
(keepfold.idmask). Every number here is made up and shaped by the rules in the module."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import idmask

CNIC = "35202-1234567-1"
NIK = "3273011506900001"  # Bandung, born 15-06-90, serial 1
NIK_WOMAN = "3273015506900002"  # the same, a woman: day 15 + 40
NID10, NID13, NID17 = "1234567890", "1234567890123", "19901234567890123"

NOTE_CNIC = "[CNIC hidden from cloud apps]"
NOTE_NIK = "[NIK hidden from cloud apps]"
NOTE_NID = "[NID hidden from cloud apps]"


def luhn_ending(prefix: str) -> str:
    """`prefix` plus the digit that makes it pass Luhn."""
    return next(prefix + str(d) for d in range(10) if idmask.luhn(prefix + str(d)))


def test_the_types_are_on_by_default(home):
    assert {"cnic", "nik", "bd_nid"} <= set(idmask.TYPES)
    assert idmask.active() == idmask.TYPES
    got = idmask.active({"privacy": {"hide_id_types": ["nik", "PAN", "nope"]}})
    assert got == ("pan", "nik")


@pytest.mark.parametrize("pre", ["", "CNIC: ", "شناختی کارڈ نمبر ", "my id is "])
def test_cnic_with_or_without_a_keyword(pre):
    assert idmask.mask(f"{pre}{CNIC}.") == f"{pre}{NOTE_CNIC}."


@pytest.mark.parametrize(
    "text",
    [
        "3520212345671",  # no dashes
        "35202 1234567 1",  # spaces, not dashes
        "35202-123456-71",  # wrong grouping
        "05202-1234567-1",  # first digit 0
        "85202-1234567-1",  # first digit 8
        "935202-1234567-1",  # a digit before
        "35202-1234567-12",  # a digit after
        "1234 " + CNIC,  # inside a longer grouped run
        CNIC + " 5678",
        "0300-1234567",  # a phone number
        "+92-300-1234567",
        "35202-1234567-A",
        "550e8400-e29b-41d4-a716-446655440000",
    ],
)
def test_cnic_left_alone(text):
    assert idmask.mask(f"x {text} y") == f"x {text} y"


@pytest.mark.parametrize("pre", ["NIK: ", "nik ", "KTP ", "No. KTP: ", "Nomor Induk Kependudukan "])
@pytest.mark.parametrize("n", [NIK, NIK_WOMAN])
def test_nik_with_a_keyword(pre, n):
    assert idmask.mask(f"{pre}{n} ok") == f"{pre}{NOTE_NIK} ok"


def test_nik_needs_a_keyword_before_it():
    assert idmask.mask(f"id {NIK}") == f"id {NIK}"
    assert idmask.mask(NIK) == NIK
    far = "NIK" + " filler words" * 4 + f" {NIK}"  # over 40 characters away
    assert idmask.mask(far) == far
    for text in (f"Nikon {NIK}", f"Technik {NIK}", f"ktpx {NIK}"):  # a keyword is a whole word
        assert idmask.mask(text) == text


@pytest.mark.parametrize(
    "n",
    [
        "1073011506900001",  # province 10
        "9573011506900001",  # province 95
        "3200011506900001",  # no regency
        "3273001506900001",  # no district
        "3273013206900001",  # day 32
        "3273014006900001",  # day 40
        "3273017206900001",  # day 72
        "3273011513900001",  # month 13
        "3273011500900001",  # month 00
        "3273011506900000",  # serial 0000
        "1734567890123456",  # a microsecond time stamp
        "327301150690000",  # 15 digits
        "32730115069000011",  # 17 digits
    ],
)
def test_nik_left_alone_when_the_shape_is_wrong(n):
    text = f"NIK {n}"
    assert idmask.mask(text) == text


def test_a_card_number_wins_over_a_nik():
    card = luhn_ending("317301150690000")  # a NIK shape, Luhn-valid, issuer prefix 31
    assert idmask._NIK_SHAPE.fullmatch(card)
    found: list = []
    out = idmask.mask(f"NIK {card}", idmask.TYPES, None, found)
    assert out == f"NIK [card ending {card[-4:]}, hidden from cloud apps]"
    assert found == ["card"]


@pytest.mark.parametrize(
    "pre", ["NID: ", "nid ", "National ID ", "national id no. ", "জাতীয় পরিচয়পত্র ", "এনআইডি: "]
)
@pytest.mark.parametrize("n", [NID10, NID13, NID17])
def test_bd_nid_with_a_keyword(pre, n):
    assert idmask.mask(f"{pre}{n}.") == f"{pre}{NOTE_NID}."


# য় is U+09DF or ya + nukta (U+09AF U+09BC); NFC keeps both, so text may carry either
YA = {"precomposed": "\u09df", "nukta": "\u09af\u09bc"}


@pytest.mark.parametrize("ya", YA.values(), ids=YA.keys())
@pytest.mark.parametrize("n", [NID10, NID13, NID17])
def test_bd_nid_keyword_with_either_spelling_of_ya(ya, n):
    word = f"\u099c\u09be\u09a4\u09c0{ya} \u09aa\u09b0\u09bf\u099a{ya}\u09aa\u09a4\u09cd\u09b0"
    assert idmask.mask(f"{word} {n}") == f"{word} {NOTE_NID}"
    assert idmask.mask(f"{word[:7]} {n}") == f"{word[:7]} {n}"  # জাতীয় alone is no keyword


def test_bd_nid_in_bengali_text_with_zero_width_joiners():
    nid = "এন\u200cআইডি"  # a ZWNJ inside the keyword is ignored
    assert idmask.mask(f"আমার {nid} {NID10} আছে") == f"আমার {nid} {NOTE_NID} আছে"


@pytest.mark.parametrize("n", [NID10, NID13, NID17])
def test_bd_nid_needs_a_keyword(n):
    assert idmask.mask(f"id {n}") == f"id {n}"
    far = "NID" + " filler words" * 4 + f" {n}"
    assert idmask.mask(far) == far
    for text in (f"Nidhi {n}", f"inside {n}", f"nidx {n}"):
        assert idmask.mask(text) == text


@pytest.mark.parametrize(
    "n",
    [
        "123456789",  # 9
        "12345678901",  # 11
        "123456789012",  # 12
        "12345678901234",  # 14
        "1234567890123456",  # 16
        "18901234567890123",  # 17, birth year 18xx
        "21901234567890123",  # 17, birth year 21xx
        "123456789012345678",  # 18
        "1234 5678 90",  # grouped
        "১২৩৪৫৬৭৮৯০",  # Bengali digits: no type here matches non-ASCII digits
    ],
)
def test_bd_nid_left_alone_when_the_digits_are_wrong(n):
    text = f"NID {n}"
    assert idmask.mask(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "call +880 1712 345678",
        "01712345678",
        "+8801712345678",
        "order 20261203141516",
        "ORD-" + NIK,
        "2026-12-03",
        "2026-12-03T10:00:00Z",
        "1700000000000000",  # microsecond epoch
        "4111 1111 1111 1112",  # fails Luhn
        "id 3520212345671",
    ],
)
def test_near_misses_stay(text):
    assert idmask.mask(text) == text


def test_a_luhn_card_stays_a_card_with_an_nid_keyword():
    card = luhn_ending("453201511283036")  # 16 digits, Visa prefix
    out = idmask.mask(f"NID {card}")
    assert out == f"NID [card ending {card[-4:]}, hidden from cloud apps]"
    assert NOTE_NID not in out


def test_found_kinds_in_text_order_of_each_type():
    found: list = []
    text = f"{CNIC}; NIK {NIK}; NID {NID10}; NID {NID17}"
    out = idmask.mask(text, idmask.TYPES, None, found)
    assert out == f"{NOTE_CNIC}; NIK {NOTE_NIK}; NID {NOTE_NID}; NID {NOTE_NID}"
    assert found == ["cnic", "nik", "bd_nid", "bd_nid"]


def test_the_label_form_keeps_no_digit():
    found: list = []
    out = idmask.mask(f"{CNIC} NIK {NIK} NID {NID13}", idmask.TYPES, "shared space", found)
    assert out == (
        "[CNIC removed: shared space] NIK [NIK removed: shared space] "
        "NID [NID removed: shared space]"
    )
    assert not any(c.isdigit() for c in out) and found == ["cnic", "nik", "bd_nid"]


def test_types_pick_what_is_hidden():
    text = f"{CNIC} NIK {NIK} NID {NID10}"
    assert idmask.mask(text, ("nik",)) == f"{CNIC} NIK {NOTE_NIK} NID {NID10}"
    assert idmask.mask(text, ("cnic",)) == f"{NOTE_CNIC} NIK {NIK} NID {NID10}"
    assert idmask.mask(text, ("bd_nid",)) == f"{CNIC} NIK {NIK} NID {NOTE_NID}"
    assert idmask.mask(text, ()) == text


def test_a_note_is_no_keyword_for_the_next_number():
    # the second number is out of the keyword's window; the first one's note must not bring it in
    text = f"NIK{' ' * 30}{NIK}, {NIK}"
    once = idmask.mask(text)
    assert once == f"NIK{' ' * 30}{NOTE_NIK}, {NIK}"
    assert idmask.mask(once) == once


TOKENS = st.sampled_from(
    [CNIC, NIK, NIK_WOMAN, NID10, NID13, NID17, "NIK", "NID", "KTP", "National ID", "এনআইডি"]
    + ["4111 1111 1111 1111", "ABCPE1234F", "passport K1234567", " ", "  ", "-", ": ", "x", "\n"]
)
PIECES = st.lists(st.one_of(TOKENS, st.text("0123456789 -", max_size=20)), max_size=12)


@settings(max_examples=300, deadline=None)
@given(
    st.text(st.characters(blacklist_categories=("N", "Cs")), max_size=200),
    st.sampled_from([None, "shared space"]),
)
def test_text_without_digits_is_never_changed(text, label):
    found: list = []
    assert idmask.mask(text, idmask.TYPES, label, found) == text and found == []


@settings(max_examples=400, deadline=None)
@given(PIECES, st.sampled_from([None, "shared space"]))
def test_mask_is_idempotent(pieces, label):
    once = idmask.mask("".join(pieces), idmask.TYPES, label)
    assert idmask.mask(once, idmask.TYPES, label) == once
