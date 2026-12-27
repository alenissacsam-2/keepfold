"""Per-page Latin spelling variants (semantic.variants): a word meets the vault's other spellings
of it by sound, each searched exactly, English pairs of different words kept apart."""

import os

import pytest
from conftest import note

from keepfold import semantic, translit
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.semantic import keyword_arm, variants
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def arm_b(monkeypatch):
    monkeypatch.setattr(variants, "ARM", "B")


def vault(root, pages):
    for name, (title, body) in pages.items():
        note(root, f"notes/{name}.md", f'title: "{title}"\n', f"# {title}\n\n{body}")
    v = Vault(root)
    return Index(v, Catalog.load(v))


@pytest.mark.parametrize(
    "a, b", [("card", "cart"), ("sleep", "slip"), ("cards", "carts"), ("luck", "lack")]
)
def test_english_pairs_are_blocked_both_ways(tmp_path, a, b):
    idx = vault(tmp_path, {"p1": ("One", f"The {a} is here."), "p2": ("Two", f"The {b} is here.")})
    assert translit.skeleton(a) == translit.skeleton(b) or (a, b) == ("luck", "lack")
    for w in (a, b):
        assert variants.hits(idx, w) == {}
        assert variants.alternatives(idx, w) == []


@pytest.mark.parametrize("a, b", [("biryani", "biriyani"), ("padhai", "padhayi")])
def test_romanised_variants_are_found_both_ways(tmp_path, a, b):
    idx = vault(tmp_path, {"pa": ("Notes", f"About {a} today."), "pb": ("More", f"About {b}.")})
    assert set(variants.hits(idx, a)) == {"pb"}
    assert set(variants.hits(idx, b)) == {"pa"}
    ph = semantic._phonetic(idx, a)
    assert ph == {"pb": pytest.approx(variants.W_VAR)}


def test_a_page_the_word_itself_matches_is_not_a_variant_hit(tmp_path):
    idx = vault(
        tmp_path,
        {"pa": ("A", "biryani and biriyani on one page."), "pb": ("B", "Only biriyani here.")},
    )
    assert set(variants.hits(idx, "biryani")) == {"pb"}  # pa holds biryani: the keyword arm's


def test_loanwords_with_two_spellings_stay_variants(tmp_path):
    assert {"chapati", "chapatti", "curry"}.isdisjoint(variants.en_core())
    assert {"card", "cart", "sleep", "slip"} <= variants.en_core()
    assert variants.kept("chapati", "chapatti")
    assert not variants.kept("card", "cart")
    assert not variants.kept("card", "card")


def test_arms_gate_different_sets(tmp_path):
    # D tests the query word only: a vault word that is no English word is still dropped for an
    # English query word; B keeps it. A is off.
    assert variants.kept("sleep", "slyp", "B") and not variants.kept("sleep", "slyp", "D")
    assert not variants.kept("sleep", "slip", "B") and not variants.kept("sleep", "slip", "D")
    assert not variants.kept("biryani", "biriyani", "A")
    assert variants.kept("biryani", "biriyani", "D")
    assert variants.homographs() <= variants.en_core()
    h = next(iter(sorted(variants.homographs())))
    assert variants.kept("zzzzzz", h, "B") and not variants.kept("zzzzzz", h, "C")


@pytest.mark.parametrize(
    "word, typed, ok",
    [
        ("biriyani", "biriyani", True),
        ("abc", "abc", False),  # short
        ("room2", "room2", False),  # digit
        ("my_var", "my_var", False),  # underscore
        ("getusername", "getUserName", False),  # camelCase in what was typed
        ("getusername", "getusername", True),
        ("भारत", "भारत", False),  # script
    ],
)
def test_eligible_words(word, typed, ok):
    assert variants.eligible(word, typed) is ok


def test_no_phw_skeleton_match_in_the_variant_path(tmp_path):
    idx = vault(tmp_path, {"pa": ("Notes", "About biryani today.")})
    # nobody holds "biriyani": today's df == 0 path puts its skeleton in the phw and latin match
    monkey = variants.ARM
    try:
        variants.ARM = "A"
        [(p0, w0)] = keyword_arm._phon_terms(idx, "biriyani")
        variants.ARM = monkey
        [(p, w)] = keyword_arm._phon_terms(idx, "biriyani")
    finally:
        variants.ARM = monkey
    assert "latin" in p0 and w0 == '"biriani"'
    assert "latin" not in p and w == ""


def test_a_forgotten_pages_word_leaves_the_map(tmp_path):
    idx = vault(
        tmp_path, {"pa": ("A", "About biryani today."), "pb": ("B", "A note on biriyani too.")}
    )
    sk = translit.skeleton("biryani")
    assert set(variants.alternatives(idx, "biriyani")) == {"biryani"}
    sm = idx._store.variants
    assert set(sm.surfaces(sk)) == {"biryani", "biriyani"}
    (tmp_path / "notes" / "pa.md").unlink()
    idx.refresh()
    idx._store.scrub()
    assert set(sm.surfaces(sk)) == {"biriyani"}
    assert variants.alternatives(idx, "biriyani") == []
    assert variants.hits(idx, "biriyani") == {}


def test_the_map_is_updated_incrementally(tmp_path):
    idx = vault(
        tmp_path, {f"p{n}": (f"Page {n}", f"Words like alpha{'b' * n} here.") for n in range(5)}
    )
    assert variants.alternatives(idx, "zebrafish") == []
    sm = idx._store.variants
    folded, refreshes = sm.stats["folded"], sm.stats["refreshes"]
    note(tmp_path, "notes/new.md", 'title: "New"\n', "# New\n\nzebrafish zebrafysh")
    idx.refresh()
    assert set(variants.alternatives(idx, "zebrafish")) == {"zebrafysh"}
    assert sm.stats["refreshes"] == refreshes + 1
    # only the terms the first read had not seen were folded: two new words (and none of the rest)
    assert sm.stats["folded"] - folded == 2
    # unchanged generation: no read at all
    variants.alternatives(idx, "zebrafish")
    assert sm.stats["refreshes"] == refreshes + 1


def test_the_scan_threads_step_brings_the_map_level(tmp_path):
    import threading

    idx = vault(tmp_path, {"pa": ("A", "About pasta today.")})
    assert variants.alternatives(idx, "biriyani") == []
    sm = idx._store.variants
    note(tmp_path, "notes/pb.md", 'title: "B"\n', "# B\n\nAbout biryani.")
    idx.refresh()
    assert sm._gen != idx._store.gen
    assert sm.step(threading.Event()) is False
    assert sm._gen == idx._store.gen
    assert set(variants.alternatives(idx, "biriyani")) == {"biryani"}


def test_arm_a_is_today(tmp_path, monkeypatch):
    monkeypatch.setattr(variants, "ARM", "A")
    idx = vault(tmp_path, {"pa": ("A", "About biryani today."), "pb": ("B", "About biriyani.")})
    assert variants.hits(idx, "biriyani") == {}
    assert os.path.exists(tmp_path)


def test_a_store_with_a_scan_thread_has_the_first_map_built_there(tmp_path, monkeypatch):
    import threading

    idx = vault(tmp_path, {"pa": ("A", "About biryani today.")})
    monkeypatch.setattr(type(idx._store), "scanning", lambda self: True)
    sm = variants.surface_map(idx)
    assert variants.alternatives(idx, "biriyani") == []  # this query goes without
    assert sm.stats["refreshes"] == 0
    assert sm.step(threading.Event()) is False  # the scan thread's turn builds it
    assert sm.stats["refreshes"] == 1
    assert variants.alternatives(idx, "biriyani") == ["biryani"]


def test_the_phonetic_cover_counts_a_variant_page(tmp_path):
    idx = vault(tmp_path, {"pa": ("A", "About biryani today."), "pb": ("B", "A note on biriyani.")})
    assert keyword_arm._cover(idx, "biriyani", phon=True) == {"pa": 1.0}
