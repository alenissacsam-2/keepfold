"""The function words added to the bn, mr and ur packs are stopwords of their pack.

The script words come from stopwords-iso (MIT); the Urdu roman "ek" and "har" are not in that
source and were added by hand. Content words are not in these lists on purpose.
"""

import pytest

from keepfold import langpack

ADDED = {
    "bn": {
        "script": [
            "আর",
            "করে",
            "আরও",
            "একটি",
            "প্রতি",
            "করতে",
            "আগেই",
            "অথবা",
            "তবু",
            "তখন",
            "যখন",
            "যদি",
        ],
    },
    "mr": {
        "script": [
            "तरी",
            "तसेच",
            "ती",
            "त्या",
            "याचा",
            "म्हणून",
            "त्यामुळे",
            "म्हणजे",
            "करून",
            "आपल्या",
        ],
    },
    "ur": {
        "script": ["ایک"],
        "roman": ["ek", "har"],
    },
}


@pytest.mark.parametrize(
    ("code", "field"),
    [(code, field) for code, fields in ADDED.items() for field in fields],
)
def test_the_added_function_words_are_stopwords_of_the_pack(code, field):
    listed = langpack.load(code)["stopwords"][field]
    missing = [word for word in ADDED[code][field] if word not in listed]
    assert missing == []


@pytest.mark.parametrize("code", sorted(ADDED))
def test_the_added_function_words_are_not_listed_twice(code):
    for field, words in ADDED[code].items():
        listed = langpack.load(code)["stopwords"][field]
        assert len(listed) == len(set(listed)), field
        assert len(set(words)) == len(words)
