"""The alias table: shorthand keys to pages, classes by exact keys only, the trie pass, and where
it abstains (ambiguous keys, a run inside another title, common words, initials of a word)."""

import shutil
from pathlib import Path

import pytest
from conftest import note

from keepfold import alias_table
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
BODY = "A long enough body about how overlapping subproblems are cached so they are solved once. "


@pytest.fixture
def table(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    note(root, "notes/dyn.md", 'title: Dynamic programming\naliases: ["DP table"]\n', BODY + "one")
    note(root, "notes/knap.md", 'title: 0/1 knapsack\naliases: ["subset sum"]\n', BODY + "two")
    note(root, "notes/dukaan.md", "title: दुकान\n", BODY + "three")
    note(root, "notes/hub.md", "title: Dynamic hub\ntags: [topic]\naliases: [dp]\n", BODY + "four")
    note(
        root, "notes/twin.md", "title: Memoisation and caching\n", BODY + "one"
    )  # same body as dyn
    note(root, "notes/dull.md", "title: dull\n", "tiny")
    idx = Index(Vault(root), Catalog.load(Vault(root)), save=False)
    yield alias_table.table_of(idx), idx
    idx.close()


def test_initials_of_a_title_name_the_page(table):
    t, _ = table
    assert t.titles_for("dp knapsack quiz")[0] == "Dynamic programming"


def test_expanded_appends_the_titles_and_leaves_other_queries_alone(table):
    _, idx = table
    assert alias_table.expanded(idx, "dp knapsack quiz").startswith("dp knapsack quiz Dynamic")
    assert alias_table.expanded(idx, "unrelated words here") == "unrelated words here"


def test_common_abbreviations_are_expanded_unless_switched_off(table, monkeypatch):
    _, idx = table
    assert "operating system" in alias_table.expanded(idx, "os paging notes")
    assert "ऑपरेटिंग सिस्टम" in alias_table.expanded(idx, "OS पेजिंग")
    assert alias_table.expanded(idx, "cost of osmosis") == "cost of osmosis"  # whole words only
    monkeypatch.setattr(alias_table, "ABBREVIATIONS_ON", False)
    assert alias_table.expanded(idx, "os paging notes") == "os paging notes"


def test_an_alias_and_the_exact_title_both_reach_the_page(table):
    t, _ = table
    assert "0/1 knapsack" in t.titles_for("a subset sum drill")
    assert t.titles_for("a dp table drill") == ["Dynamic programming"]
    assert t.titles_for("dynamic programming please") == []  # the title is in the query already


def test_a_hub_never_enters_the_table(table):
    t, _ = table
    assert "Dynamic hub" not in t.title.values()
    assert "dynamic hub" not in t.keys


def test_identical_bodies_share_a_class_and_the_cheapest_member_is_served(table):
    t, _ = table
    assert t.find("dyn") == t.find("twin")
    assert t.titles_for("memoisation and caching") == ["Dynamic programming"]  # the shorter title


def test_a_short_body_joins_no_class(table):
    t, _ = table
    assert [i for i in t.parent if t.find(i) == t.find("dull")] == ["dull"]


def test_a_script_title_is_found_by_its_latin_reading(table):
    t, _ = table
    assert t.titles_for("dukaan kholna") == ["दुकान"]


def test_a_class_over_the_limit_is_not_served():
    t = alias_table.AliasTable()
    for n in range(alias_table.MAX_CLASS + 1):
        t.parent[f"x{n}"], t.title[f"x{n}"] = "x0", f"Title {n}"
    t._add(t.keys, "shared", "x0", join=False)
    assert t.titles_for("shared") == []


def test_the_trie_finds_the_longest_phrase_once(table):
    t, _ = table
    assert t.phrases_in("my dynamic programming and dp") == ["dynamic programming", "dp"]


def test_a_key_of_stopwords_names_nothing():
    assert alias_table._key("for in") is None
    assert alias_table._key("DP table") == "dp table"


def build_table(tmp_path, pages, vocab=None):
    """A table over `pages` ({id: (front matter lines, body)}) with a word-count source."""
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    for i, (front, body) in pages.items():
        note(root, f"{i}.md" if "/" in i else f"notes/{i}.md", front, body)
    idx = Index(Vault(root), Catalog.load(Vault(root)), save=False)
    t = alias_table.table_of(idx)
    if vocab:
        t.vocab = vocab
    return t, idx, root


def test_an_area_page_is_the_dearest_member_of_its_class(tmp_path):
    pages = {
        "areas/os.sched": ("id: os.sched\ntitle: CPU scheduling\nkind: area\n", BODY + "area"),
        "concepts/cpu-scheduling": (
            'title: CPU scheduling algorithms\naliases: ["FCFS"]\n',
            BODY + "concept",
        ),
    }
    t, idx, _ = build_table(tmp_path, pages)
    assert t.find("os.sched") == t.find("cpu-scheduling")  # the area's title is the id's words
    assert t.titles_for("an fcfs drill") == ["CPU scheduling algorithms"]  # shorter, but broad
    idx.close()


def test_a_key_that_names_two_pages_abstains(tmp_path):
    pages = {
        "a": ('title: Round robin scheduling\naliases: ["rr"]\n', BODY + "a"),
        "b": ('title: Round robin DNS\naliases: ["rr"]\n', BODY + "b"),
        "c": ('title: Quorum reads\naliases: ["qr drill"]\n', BODY + "c"),
    }
    t, idx, _ = build_table(tmp_path, pages)
    assert t.find("a") != t.find("b")  # a shared alias is not an equivalence
    assert t.titles_for("an rr question") == []
    assert t.titles_for("a qr drill") == ["Quorum reads"]
    idx.close()


def test_a_key_inside_another_title_abstains(tmp_path):
    pages = {
        "emb": ('title: Embeddings\naliases: ["top-k"]\n', BODY + "e"),
        "heap": ("title: Heaps and top-k\n", BODY + "h"),
        "fen": ('title: Fenwick tree\naliases: ["bit range"]\n', BODY + "f"),
    }
    t, idx, _ = build_table(tmp_path, pages)
    assert t.titles_for("a top k stream") == []
    assert t.titles_for("a bit range sum") == ["Fenwick tree"]
    idx.close()


def test_one_or_two_common_words_never_expand(tmp_path):
    pages = {
        "w": ('title: Window functions\naliases: ["sliding frame", "sliding frame sum"]\n', BODY)
    }
    t, idx, _ = build_table(tmp_path, pages, lambda words: (100, dict.fromkeys(words, 50)))
    assert t.titles_for("a sliding frame question") == []  # both words are in half the pages
    assert t.titles_for("a sliding frame sum question") == ["Window functions"]  # three words
    t.vocab, t._df = lambda words: (100, {}), {}  # now neither word is common
    assert t.titles_for("a sliding frame question") == ["Window functions"]
    idx.close()


def test_initials_need_a_short_word_that_is_not_common(tmp_path):
    pages = {
        "m1": ("title: Memory access patterns\n", BODY + "m"),
        "d1": ("title: Data structures and algorithms in practice\n", BODY + "d"),
        "k1": ("title: Kubernetes architecture\n", BODY + "k"),
        "a1": ("title: Auth Code Flow\n", BODY + "a"),
    }
    t, idx, _ = build_table(tmp_path, pages, lambda words: (1000, {"map": 900}))
    assert t.titles_for("the map of it") == []  # initials "map", but "map" is in 90% of the pages
    assert t.titles_for("a dsaaip question") == []  # six words: no initials key at all
    assert t.titles_for("plan ka batao") == []  # "ka" is a Roman Hindi function word
    assert t.titles_for("acf notes") == ["Auth Code Flow"]
    t.vocab, t._df = lambda words: (1000, {}), {}  # "map" is rare now
    assert t.titles_for("the map of it") == ["Memory access patterns"]
    idx.close()


def test_a_page_change_works_out_only_that_pages_keys(tmp_path):
    pages = {"w": ("title: Window functions\n", BODY + "w")}
    alias_table._keys_of.cache_clear()
    t, idx, root = build_table(tmp_path, pages)
    built = alias_table._keys_of.cache_info().misses
    note(root, "notes/w.md", 'title: Window functions\naliases: ["frames"]\n', BODY + "w2")
    idx.refresh()
    t2 = alias_table.table_of(idx)
    assert t2 is not t and "frames" in t2.keys
    assert alias_table._keys_of.cache_info().misses == built + 1
    assert alias_table.table_of(idx) is t2  # the same generation is not built again
    idx.close()


def test_an_indic_expansion_follows_the_language_the_query_is_in(table):
    _, idx = table
    en, hi, ml = "operating system", "ऑपरेटिंग सिस्टम", "ഓപ്പറേറ്റിംഗ് സിസ്റ്റം"
    english = alias_table.expanded(idx, "how does the OS translate a virtual address")
    assert en in english and hi not in english and ml not in english
    swahili = alias_table.expanded(idx, "nitaandikaje CV bila uzoefu wa kazi")
    assert "curriculum vitae resume" in swahili and "रिज्यूमे" not in swahili
    assert hi in alias_table.expanded(idx, "OS के paging notes")  # Devanagari word
    assert ml not in alias_table.expanded(idx, "OS के paging notes")
    assert ml in alias_table.expanded(idx, "OS എന്താണ്")  # Malayalam script
    assert hi not in alias_table.expanded(idx, "OS എന്താണ്")
    assert hi in alias_table.expanded(idx, "OS ka paging kya hai")  # two Roman Hindi words
    assert ml not in alias_table.expanded(idx, "OS ka paging kya hai")
