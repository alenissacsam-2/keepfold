"""Every decimal digit (Unicode Nd) of every script folds to its ASCII digit in search, on the
index side and the query side alike, so digits typed on one keyboard find those saved on another."""

import shutil
import unicodedata
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.textnorm import normalize_for_search as norm
from keepfold.vault import Vault

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
FIVES = "५৫௫٥۵๕៥၅"  # Devanagari Bengali Tamil Arabic-Indic Persian Thai Khmer Myanmar


def ids(hits):
    return sorted(h["id"] for h in hits)


def _index(tmp_path, pages):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    vault = Vault(root)
    for pid, (title, body) in pages.items():
        vault.create_note("problem", pid, {"title": title}, f"# x\n{body}\n")
    return Index(vault, Catalog.load(vault))


def test_ascii_digit_finds_the_native_digits_of_every_script(tmp_path):
    pages = {f"d{i}": ("page", f"number {c}") for i, c in enumerate(FIVES)}
    pages["six"] = ("page", "number ٦")  # a different digit never matches
    idx = _index(tmp_path, pages)
    assert ids(idx.find("5")) == sorted(k for k in pages if k != "six")
    for c in FIVES:
        assert ids(idx.find(c)) == ids(idx.find("5"))


def test_a_year_finds_it_in_either_digit_set_both_ways(tmp_path):
    idx = _index(
        tmp_path,
        {
            "fa": ("p", "سال ۱۴۰۳"),
            "en": ("p", "year 1403"),
            "hi": ("p", "वर्ष २०२५"),
            "e": ("p", "y 2025"),
        },
    )
    assert ids(idx.find("1403")) == ids(idx.find("۱۴۰۳")) == ["en", "fa"]
    assert ids(idx.find("2025")) == ids(idx.find("२०२५")) == ["e", "hi"]


def test_a_mixed_token_keeps_its_letters_and_other_numerals_stay():
    assert norm("५वाँ") == "5वाँ"
    assert norm("H₂O ² ① ½") == "H₂O ² ① ½"  # No, not Nd
    assert norm("२०२५-०१-०९") == "2025-01-09"


@given(st.text())
def test_the_digit_fold_is_idempotent_and_leaves_ascii_alone(s):
    assert norm(norm(s)) == norm(s)
    ascii_s = s.encode("ascii", "ignore").decode()
    assert norm(ascii_s) == ascii_s


def test_every_bmp_nd_character_folds_to_its_value():
    for cp in range(0x80, 0x10000):
        c = chr(cp)
        if unicodedata.category(c) == "Nd":
            assert norm(c) == str(unicodedata.decimal(c)), hex(cp)
        else:
            assert norm(c) == c or not c.isdecimal(), hex(cp)


def test_each_native_digit_folds_inside_text_of_every_kind():
    for ctx in ("{}", "abc {} x", "हिंदी {} पाठ", "മലയാളം {} പാഠം", "café {} e\u0301", "كَتَبَ {}"):
        assert norm(ctx.format("५")) == norm(ctx.format("5")), ctx
        assert norm(ctx.format("൫")) == norm(ctx.format("5")), ctx
