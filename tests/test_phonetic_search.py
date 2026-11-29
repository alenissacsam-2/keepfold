"""SEARCH3b: the phonetic arm (index `phon`, semantic._phonetic) finds Hindi and Malayalam
typed in the other script, leaves English rankings alone, and `recall --explain` traces it."""

import shutil
from pathlib import Path

import pytest
from conftest import FakeEmbed, note
from typer.testing import CliRunner

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
ENGLISH = ["two pointers", "array basics", "two sum", "off-by-one loop", "vehicle",
           "pasta recipe", "sorted array", "data structures"]


def english(r):
    note(r, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor basics.")
    note(r, "notes/pasta.md", "title: Pasta\n", "# Pasta\n\nA recipe from the kitchen.")


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    english(r)
    return r


@pytest.fixture
def mixed(root):
    note(root, "notes/itihas.md", 'title: "भारत का इतिहास"\n',
         "# भारत का इतिहास\n\nभारत का इतिहास बहुत पुराना है।")
    note(root, "notes/biriyani.md", 'title: "ബിരിയാണി"\n',
         "# ബിരിയാണി\n\nകോഴിക്കോട് ബിരിയാണി, എന്റെ കുറിപ്പുകൾ.")
    note(root, "notes/bharat-trip.md", "title: Bharat trip\n", "# Bharat trip\n\nA long train.")
    return root


def index(root) -> Index:
    v = Vault(root)
    return Index(v, Catalog.load(v))


def ids(hits):
    return [h["id"] for h in hits]


@pytest.mark.parametrize("embed", [None, FakeEmbed])
@pytest.mark.parametrize("query, want", [("bharat ka itihas", "itihas"),
                                         ("biriyani", "biriyani"),
                                         ("kozhikode biriyani", "biriyani"),
                                         ("ente kurippukal", "biriyani")])
def test_romanised_query_finds_the_script_page(mixed, query, want, embed):
    hits = semantic.recall(index(mixed), query, embed and embed(), hops=0)
    # keyword only, "Bharat trip"'s exact title word (x1) outranks the sound-alike (x0.6);
    # with the model, its 1-in-3 keyword cover is under MIN_KW_COVER
    assert ids(hits)[0] == want or embed is None and want in ids(hits)


def test_a_latin_query_never_meets_latin_text_through_the_arm(mixed):
    assert semantic._phonetic(index(mixed), "bhaarat") == {"itihas": 1.0}


def test_script_query_finds_the_romanised_name_after_the_exact_page(mixed):
    hits = semantic.recall(index(mixed), "भारत", hops=0)
    assert ids(hits)[:2] == ["itihas", "bharat-trip"]
    assert semantic.recall(index(mixed), "बिरयानी", hops=0) == []  # biryani != biriyani


def test_without_the_arm_the_romanised_query_finds_nothing(mixed, monkeypatch):
    monkeypatch.setattr(semantic, "_phonetic", lambda index, query: {})
    assert "itihas" not in ids(semantic.recall(index(mixed), "bharat ka itihas", hops=0))


@pytest.mark.parametrize("embed", [None, FakeEmbed])
def test_english_rankings_are_unchanged(root, mixed, monkeypatch, embed):
    idx = index(root)
    got = {q: semantic.recall(idx, q, embed and embed()) for q in ENGLISH}
    assert idx.db.execute("SELECT count(*) FROM phon WHERE phon MATCH '{names body} : "
                          "barat OR biriyani'").fetchone()[0] == 2  # the arm has script pages
    monkeypatch.setattr(semantic, "_phonetic", lambda index, query: {})
    assert got == {q: semantic.recall(idx, q, embed and embed()) for q in ENGLISH}


def test_english_only_vault_has_no_script_skeletons(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    english(r)
    idx = index(r)
    assert idx.db.execute("SELECT count(*) FROM phon WHERE names != '' OR body != ''"
                          ).fetchone()[0] == 0
    assert semantic._phonetic(idx, "two pointers") == {}


def test_a_refresh_replaces_the_page_skeleton(mixed):
    import os
    idx = index(mixed)
    p = mixed / "notes" / "itihas.md"
    p.write_text('---\ntitle: "दिल्ली"\n---\nदिल्ली की सर्दी\n', encoding="utf-8")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert idx.refresh() == 1
    assert "itihas" not in semantic._phonetic(idx, "itihas")
    assert "itihas" in semantic._phonetic(idx, "sardi")
    rows = idx.db.execute("SELECT count(*) FROM phon").fetchone()[0]
    assert rows == idx.db.execute("SELECT count(*) FROM fts").fetchone()[0]


def test_recall_explain_traces_the_reading_and_the_phonetic_arm(mixed, monkeypatch):
    from keepfold import recall_log

    run = CliRunner().invoke(app, ["recall", "bharat ka itihas", "--hops", "0", "--explain",
                                   "--vault", str(mixed)])
    assert run.exit_code == 0, run.output
    out = run.output
    assert 'read as: topic "bharat ka itihas"; range none; order none; services none; ' \
           "intent search" in out
    assert "arms: cosine x0 (no model), BM25 x1, phonetic BM25 x0.6; rerank off:" in out
    line = out.splitlines()[out.splitlines().index(next(
        s for s in out.splitlines() if "itihas — " in s)) + 1]
    assert "cos -  kw 0.000  ph 1.000  fused 0.600" in line
    assert recall_log.rows(Vault(mixed)) == []
    run = CliRunner().invoke(app, ["recall", "what did I watch on youtube last week",
                                   "--explain", "--vault", str(mixed)])
    assert run.exit_code == 0, run.output
    assert "services YouTube; intent list" in run.output and "Searched: YouTube, " in run.output
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    run = CliRunner().invoke(app, ["recall", "bharat", "--explain", "--vault", str(mixed)])
    assert "cosine x0.7, BM25 x0.3, phonetic BM25 x0.18; rerank off" in run.output
    # SEARCH4b: bge-small is English-only, so a question in script ranks by its words alone
    run = CliRunner().invoke(app, ["recall", "भारत", "--explain", "--vault", str(mixed)])
    assert "cosine x0 (an English model; the question is not in Latin script), BM25 x1, " \
           "phonetic BM25 x0.6; rerank off" in run.output
