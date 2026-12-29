"""The preference-line vectors persist in `.keepfold/pref-vec.json`, so a fresh process's first
meaning-ranked prime embeds no line it has seen (it cost 2 to 11 s on 150 lines)."""

import json

import pytest
from conftest import FakeEmbed

from keepfold import semantic
from keepfold.prime import preferences
from keepfold.vault import Vault

LINES = ["Style: car motor notes", "Style: pasta recipe first", "Tools: kitchen car always"]


@pytest.fixture
def vault(root, monkeypatch):
    embed = FakeEmbed()
    monkeypatch.setattr(semantic, "_embedder", embed)
    monkeypatch.setattr(preferences, "_VECS_OF", [None])
    monkeypatch.setattr(preferences, "_VECS", {})
    return Vault(root), embed


def _fresh_process():
    preferences._VECS.clear()
    preferences._VECS_OF[0] = None


def test_a_cached_process_ranks_like_a_fresh_embed_with_no_embed_call(vault):
    v, embed = vault
    first = preferences.similarity("car recipe", LINES, v)
    assert len(set(first)) > 1  # real, different cosines
    assert (v.root / preferences.PATH).is_file()
    embed.texts.clear()
    _fresh_process()
    assert preferences.similarity("car recipe", LINES, v) == first
    assert embed.texts == [semantic.QUERY_PREFIX + "car recipe"]  # the prompt only
    _fresh_process()
    assert preferences.similarity("car recipe", LINES) == first  # no vault: a plain embed


def test_a_changed_line_is_embedded_again_and_the_rest_are_not(vault):
    v, embed = vault
    preferences.similarity("x", LINES, v)
    embed.texts.clear()
    _fresh_process()
    preferences.similarity("x", [*LINES[:2], "Tools: cooking vehicle never"], v)
    assert [t for t in embed.texts if not t.startswith(semantic.QUERY_PREFIX)] == [
        "Tools: cooking vehicle never"
    ]


def test_another_model_does_not_reuse_the_cache(vault):
    v, embed = vault
    preferences.similarity("x", LINES, v)
    embed.texts.clear()
    _fresh_process()
    embed.preset = "other-model"
    preferences.similarity("x", LINES, v)
    assert set(LINES) <= set(embed.texts)
    assert json.loads((v.root / preferences.PATH).read_text("utf-8"))["model"] == "other-model"


def test_nothing_is_written_without_an_embedder(vault, monkeypatch):
    v, _ = vault
    monkeypatch.setattr(semantic, "_embedder", None)
    assert preferences.similarity("x", LINES, v) is None
    assert not (v.root / preferences.PATH).exists()


def test_only_the_current_lines_keep_a_row(vault):
    v, _ = vault
    preferences.similarity("x", LINES, v)
    _fresh_process()
    preferences.similarity("x", [*LINES[:2], "Tools: cooking vehicle never"], v)
    rows = json.loads((v.root / preferences.PATH).read_text("utf-8"))["rows"]
    assert set(rows) == {preferences._hash(t) for t in [*LINES[:2], "Tools: cooking vehicle never"]}


def test_a_forget_removes_the_saved_vectors(vault):
    from typer.testing import CliRunner

    from keepfold.cli import app

    v, _ = vault
    preferences.similarity("x", LINES, v)
    assert (v.root / preferences.PATH).is_file()
    r = CliRunner().invoke(app, ["forget", "lc-1", "--vault", str(v.root), "--yes"], input="")
    assert r.exit_code == 0, r.output
    assert not (v.root / preferences.PATH).exists()  # no row of a forgotten line survives
    assert not preferences._VECS
