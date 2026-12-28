"""DATEGRAM: "last year MONTH" and a month with its year in the Indian packs (Bengali, Urdu,
Marathi, Telugu, Tamil, Nepali, Gujarati, Konkani, Sinhala) and in Thai, Burmese, Khmer and Arabic,
which have no pack. The words are machine drafts."""

from datetime import date

import pytest

from keepfold import dates

TODAY = date(2026, 12, 28)


def month(y, m, last):
    return date(y, m, 1), date(y, m, last)


MARCH_25, OCT_25 = month(2025, 3, 31), month(2025, 10, 31)
CASES = [
    ("গত বছর মার্চে পরীক্ষার রুটিন", MARCH_25),  # Bengali
    ("پچھلے سال مارچ میں لیب کے وائیوا کے بارے میں", MARCH_25),  # Urdu
    ("गेल्या वर्षी मार्चमध्ये तयारी", MARCH_25),  # Marathi
    ("గత సంవత్సరం మార్చిలో ఉగాది", MARCH_25),  # Telugu
    ("கடந்த ஆண்டு மார்ச்சில் நடனம்", MARCH_25),  # Tamil
    ("गत वर्ष मार्चमा होलीको योजना", MARCH_25),  # Nepali
    ("ઓક્ટોબર 2025માં ગરબા", OCT_25),  # Gujarati: the other spelling of October, a suffixed year
    ("2025 මාර්තු මාසයේ පයිතන්", MARCH_25),  # Sinhala: Gregorian names
    ("ปีที่แล้วเดือนมีนาคมฉันจดอะไร", MARCH_25),  # Thai
    ("เดือนตุลาคม 2025 ฉันจด", OCT_25),
    ("เดือนตุลาคม 2568 ฉันจด", OCT_25),  # a Buddhist year
    ("ပြီးခဲ့တဲ့နှစ် မတ်လမှာ", MARCH_25),  # Burmese
    ("၂၀၂၅ အောက်တိုဘာမှာ", OCT_25),  # Burmese digits
    ("កាលពីខែមីនាឆ្នាំមុនខ្ញុំ", MARCH_25),  # Khmer: month, then last year
    ("ខែតុលា ២០២៥ ខ្ញុំ", OCT_25),  # Khmer digits
    ("ماذا كتبت في أكتوبر 2025 عن", OCT_25),  # Arabic
    ("في اكتوبر ٢٠٢٥ ماذا", OCT_25),  # no hamza, Arabic-Indic digits
    ("في تشرين الأول 2025 ماذا", OCT_25),  # the Levantine name
    ("العام الماضي آذار", MARCH_25),
]


@pytest.mark.parametrize(("text", "want"), CASES)
def test_reads_the_month(text, want):
    assert dates.when(text, TODAY) == want


def test_a_bare_month_of_last_year_not_suffixed_is_still_last_year():
    # `_INDIC` reads a bare Devanagari month as the last one gone: this year's March, wrongly
    assert dates.when("गेल्या वर्षी मार्च", TODAY) == MARCH_25


@pytest.mark.parametrize("text", ["เดือนมีนาคมฉันจดอะไร", "မတ်လမှာ ဘာ", "في أكتوبر ماذا", "ماذا"])
def test_a_month_with_no_year_is_not_read(text):
    assert dates.when(text, TODAY) is None


def test_english_and_hindi_read_as_before():
    assert dates.when("last year in March", TODAY) == dates.when("in March", TODAY)
    assert dates.when("पिछले साल मार्च 2025", TODAY) == MARCH_25
