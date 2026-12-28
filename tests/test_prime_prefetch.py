"""A prime embeds its prompt, its keyphrase and the hub text in ONE `embed` call (the batch fills
`query_vector`'s LRU), not one call each: same vectors, same prime."""

import re

import numpy as np
import pytest
from conftest import _vault, note

from keepfold import semantic
from keepfold.mcp_server import Keepfold
from keepfold.semantic import presets, vector_fill
from keepfold.tools.prime_blocks import keyphrase
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def _lru(monkeypatch):
    monkeypatch.setattr(semantic, "QUERY_LRU", 64)  # conftest turns it off


PREFETCH = semantic.prefetch_queries
MODEL = "BAAI/bge-small-en-v1.5"
WORDS = ["alpha", "beta", "gamma", "delta", "kiln"]
PROMPT = "what do I know about alpha kiln?"


class Axes:
    """A text is the sum of its words' axes; it keeps every call's texts."""

    model = MODEL

    def __init__(self):
        self.calls: list[list[str]] = []

    def __call__(self, texts):
        self.calls.append(list(texts))
        out = np.zeros((len(texts), len(WORDS)), dtype=np.float32)
        for k, text in enumerate(texts):
            for w in re.findall(r"\w+", text.lower()):
                if w in WORDS:
                    out[k, WORDS.index(w)] += 1
        return out


def _brain(root):
    for n, w in enumerate(WORDS * 3):
        note(root, f"notes/p{n:02d}.md", f"title: P{n:02d}\n", f"# P{n:02d}\n\nA page on {w}.")
    return Keepfold(Vault(root))


def _prime(root, monkeypatch, batch: bool):
    """(the prime, the embedder, the calls that embedded the prompt's three texts)."""
    embed = Axes()
    monkeypatch.setattr(semantic, "_embedder", embed)
    monkeypatch.setattr(semantic, "prefetch_queries", PREFETCH if batch else lambda *a, **k: None)
    vector_fill._QUERIES.clear()
    out = _brain(root).keepfold_prime(PROMPT)
    texts = {PROMPT, presets.QUERY_PREFIX + PROMPT, presets.QUERY_PREFIX + keyphrase(PROMPT)}
    return out, embed, [c for c in embed.calls if texts & set(c)]


def test_a_prime_embeds_its_query_texts_in_one_call(tmp_path, monkeypatch):
    old_out, _, old = _prime(_vault(tmp_path / "a", commit=True), monkeypatch, batch=False)
    assert len(old) == 3 and all(len(c) == 1 for c in old)  # the old way: a call per text
    new_out, _, new = _prime(_vault(tmp_path / "b", commit=True), monkeypatch, batch=True)
    assert len(new) == 1 and sorted(new[0]) == sorted(c[0] for c in old)  # the same texts, one call
    assert new_out["context"] == old_out["context"] and new_out["next"] == old_out["next"]


def test_the_batch_holds_the_single_vectors(monkeypatch):
    embed = Axes()
    texts = [presets.QUERY_PREFIX + "alpha kiln", "alpha", presets.QUERY_PREFIX + "gamma beta"]
    vector_fill._QUERIES.clear()
    vector_fill.query_vectors(embed, texts)
    assert len(embed.calls) == 1
    for t in texts:
        got = vector_fill.query_vector(embed, t)
        assert not got.flags.writeable and got.dtype == np.float32
        np.testing.assert_allclose(got, embed([t])[0], rtol=0, atol=1e-6)
    assert len(embed.calls) == 1 + len(texts)  # only the checks above embedded again


def test_one_missing_text_or_a_kept_one_is_left_to_query_vector(monkeypatch):
    embed = Axes()
    vector_fill._QUERIES.clear()
    vector_fill.query_vectors(embed, ["alpha"])
    assert embed.calls == []
    vector_fill.query_vector(embed, "alpha")
    vector_fill.query_vectors(embed, ["alpha", "alpha", "beta"])  # "alpha" is kept, "beta" alone
    assert len(embed.calls) == 1
