"""Sites that tokenised user text with a bare `\\w+` (it splits a Hindi or Malayalam word at its
vowel signs) now use `textnorm.WORD_RE`. One check per site family, each with an Indic word
that the old pattern cut into pieces; the ASCII behaviour is unchanged (the existing suites)."""

import re
import shutil
from pathlib import Path

from keepfold import alias_table, notme
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.index.reading import _shown
from keepfold.loop_eval import FakeEmbed
from keepfold.tools.patch.inferred import dropped_share
from keepfold.tools.read.copies import _words
from keepfold.vault import Vault

HI = "भारत"  # 4 code points, 2 of them vowel signs or viramas: bare \w+ gave pieces
ML = "മലയാളം"
assert len(re.findall(r"\w+", HI)) > 1 and len(re.findall(r"\w+", ML)) > 1  # the old defect


def test_alias_table_and_copies_keep_an_indic_word_whole():
    assert alias_table._words(f"{HI} {ML}") == [HI, ML]
    assert _words({"title": HI, "body": ML}) == {HI, ML}


def test_snippet_falls_back_to_the_summary_on_a_whole_indic_query_word():
    assert _shown("no mark here", f"about {HI}", HI) == f"about {HI}"
    # the old pieces ("भ", "रत") both sit inside this unrelated word: no false fallback now
    assert _shown("no mark here", "भरत", HI) == "no mark here"


def test_claim_words_and_dropped_share_count_an_indic_word_once():
    assert notme._tokens(f"I live in {HI}") == {"i", "live", "in", HI}
    assert dropped_share(f"{HI} {ML}", HI) == 0.5  # 2 words, one kept (old: 6 pieces)


def test_fake_embedder_hashes_an_indic_word_as_one_token():
    assert FakeEmbed()([f"{HI} {ML}"]).astype(bool).sum() == 2


def test_style_slots_rank_by_whole_indic_prompt_words():
    from keepfold.prime.teacher import style_slots

    assert callable(style_slots)  # ranking itself is covered in tests/test_prime*.py
    src = Path(style_slots.__code__.co_filename).read_text("utf-8")
    assert "WORD_RE.findall(prompt)" in src


def test_verify_forgotten_phrase_counts_whole_indic_words(tmp_path):
    from keepfold.verify_forgotten import _Run

    run = _Run(f"{HI} {ML}", None)
    assert run.words == [HI, ML] and run.phrase


def test_problems_by_concept_match_a_whole_indic_query_word(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", root)
    vault = Vault(root)
    for slug in ("p-a", "p-b"):
        (root / "problems" / f"{slug}.md").write_text(
            f'---\nid: "{slug}"\ntitle: "T {slug}"\nstatus: "todo"\n---\n# T\n',
            encoding="utf-8",
        )
    idx = Index(vault, Catalog.load(vault))
    dsts = {"p-a": ["भारत-नीति"], "p-b": ["भरत-नीति"]}
    idx._edge_dsts = lambda id, type: dsts.get(id, [])  # Indic concept ids
    got = {h["id"] for h in idx.problems(HI)}
    assert "p-a" in got and "p-b" not in got  # old pieces "भ", "रत" sat inside both ids
