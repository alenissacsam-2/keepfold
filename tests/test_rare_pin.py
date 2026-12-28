"""E-RARE: the rare query term (keyword_arm.rare_terms), kept after arms B and C were removed
(docs/benchmarks/search.md, E-RARE): the abstention features read it."""

import pytest
from conftest import note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.semantic import keyword_arm
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORDS = "alpha beta gamma delta".split()
FILLER = "alpha " * 10


@pytest.fixture
def idx(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()
    pages = {
        "inv": "Receipt INV-2231 " + FILLER,  # the code id, long query: cover 2 of 5 terms
        "zeph": "Zephyrine " + FILLER,  # a lone rare word and nothing else of the query
        "both": "Orchard shipment Zephyrine " + FILLER,  # a rare word and two other terms
    }
    for i in range(12):  # common words: orchard, shipment, amount, order each in several pages
        pages[f"c{i}"] = f"amount order {'orchard' if i % 2 else 'shipment'} " + FILLER
    for name, body in pages.items():
        note(root, f"notes/{name}.md", f"title: {name}\n", f"# {name}\n\n{body}")
    monkeypatch.setitem(semantic.FUSION, semantic.MODEL, semantic.fusion()._replace(floor=0.5))
    v = Vault(root)
    return Index(v, Catalog.load(v))


LONG_CODE = "what was the amount on INV-2231 for the orchard shipment"


def test_the_rare_rule_is_deterministic(idx):
    got = keyword_arm.rare_terms(idx, LONG_CODE)
    assert got == ["2231"] and got == keyword_arm.rare_terms(idx, LONG_CODE)
    # a rare term needs 4 letters or a digit, df 1 to the cut, and is no stopword
    assert keyword_arm.rare_terms(idx, "inv") == []  # 3 letters, no digit
    assert keyword_arm.rare_terms(idx, "amount order") == []  # df 12 each
    assert keyword_arm.rare_terms(idx, "nonexistentword") == []  # df 0
    assert keyword_arm.rare_df_cut(idx) == keyword_arm.RARE_DF_FLOOR  # a rare vault: the floor


def test_a_token_in_many_pages_is_not_rare(idx):
    assert "orchard" not in keyword_arm.rare_terms(idx, "orchard zephyrine")  # df 7 > cut 5
    assert keyword_arm.rare_terms(idx, "orchard zephyrine") == ["zephyrine"]  # df 2
