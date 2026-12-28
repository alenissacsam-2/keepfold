"""X2.14: Hindi and Malayalam prime stays under 1.5x the English tokens per character.
docs/benchmarks/prereg/X2.14.md). Needs a local tokenizer.json, named by KEEPFOLD_INDIC_TOKENIZER;
without it the test skips (nothing is downloaded)."""

import os
from pathlib import Path
from unittest import mock

import pytest
from conftest import FakeEmbed
from prime_indic import measure

from keepfold import semantic

TOK = os.environ.get("KEEPFOLD_INDIC_TOKENIZER")
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not TOK or not Path(TOK).is_file(), reason="no local tokenizer.json"),
]


def test_indic_prime_is_under_one_and_a_half_times_english(tmp_path):
    with (
        mock.patch.object(semantic, "_embedder", FakeEmbed()),
        mock.patch("pathlib.Path.home", classmethod(lambda cls: tmp_path / "home")),
    ):
        res = measure(tmp_path, Path(TOK))
    assert res["ratio"]["hi"] < 1.5 and res["ratio"]["ml"] < 1.5, res["ratio"]
