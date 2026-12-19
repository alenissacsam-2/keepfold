"""The night pass `nli` tick's speed seams: the no-change fingerprint, the deadline in
every long loop, and the FTS partner search. The pass itself is tested in test_night_nli.py."""

import time
from types import SimpleNamespace

import pytest
from conftest import note
from test_night_nli import FAR, flags, page, tick

from keepfold import harvest
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.night import nli
from keepfold.night.ledger import Ledger
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    r.mkdir()
    (r / ".keepfold").mkdir()
    return r


def two_pages(r):
    page(r, "aa-pay", "I paid 450 rupees for the Kindle book.")
    page(r, "bb-pay", "I paid 900 rupees for the Kindle book.")


def test_a_tick_with_nothing_changed_returns_at_the_fingerprint(root, monkeypatch):
    two_pages(root)
    assert tick(root)["pages"] == 2
    tick(root)  # nothing to do: this one stores the fingerprint
    assert Ledger(Vault(root)).meta("nli_fp")
    monkeypatch.setattr(harvest, "quiet", lambda evs: pytest.fail("the full tick ran"))
    assert tick(root) == {"pages": 0, "pairs": 0, "flags": 0, "model_pairs": 0, "left": 0}


def test_an_edited_page_breaks_the_fingerprint(root):
    two_pages(root)
    tick(root)
    tick(root)
    time.sleep(0.02)
    page(root, "aa-pay", "I paid 450 rupees for the Kindle book today, in cash.")
    assert tick(root)["pages"] == 1


def test_a_renamed_page_breaks_the_fingerprint(root):
    """A rename keeps the size and the mtime but gives the page a new id: never read, so checked."""
    note(root, "notes/aa-pay.md", 'title: "A"\n', "I paid 450 rupees for the Kindle book.")
    note(root, "notes/bb-pay.md", 'title: "B"\n', "I paid 900 rupees for the Kindle book.")
    tick(root)
    tick(root)
    old = root / "notes" / "bb-pay.md"
    new = root / "notes" / "cc-pay.md"  # same length name, same bytes, same mtime
    old.rename(new)
    out = tick(root)
    assert out["pages"] == 1 and out["left"] == 0


def test_a_forgotten_ledger_row_is_checked_again(root):
    two_pages(root)
    tick(root)
    tick(root)
    led = Ledger(Vault(root))
    led.forget(["aa-pay"])
    led.close()
    assert tick(root)["pages"] == 1


def test_a_new_rules_version_breaks_the_fingerprint(root, monkeypatch):
    two_pages(root)
    tick(root)
    tick(root)
    monkeypatch.setattr(nli, "RULES", "r2")
    assert tick(root)["pages"] == 2


def test_a_tick_past_its_deadline_does_no_page_and_marks_none_done(root):
    two_pages(root)
    out = tick(root, until=time.monotonic() - 1)
    assert out["pages"] == 0 and out["left"] == 2 and not flags(root)
    assert tick(root, until=FAR)["pages"] == 2


def test_a_deadline_inside_the_partner_loop_leaves_the_page_undone(root, monkeypatch):
    two_pages(root)
    real, late = nli._search, []

    def search(idx, text, dfs=None):
        late.append(1)  # from here on the clock is past the deadline
        return real(idx, text, dfs)

    clock = SimpleNamespace(monotonic=lambda: 10**6 if late else 0.0, time=time.time)
    monkeypatch.setattr(nli, "_search", search)
    monkeypatch.setattr(nli, "time", clock)
    out = tick(root, until=100.0)
    assert out["pages"] == 0 and out["left"] == 2 and late


def test_the_search_finds_the_pages_that_say_the_same_things(root):
    page(root, "aa-pay", "Priya Nair paid 450 rupees for the Kindle book.")
    page(root, "bb-pay", "Priya Nair paid 900 rupees for the Kindle book.")
    page(root, "cc-other", "Marcus Hale grows tomatoes behind the barn.")
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    try:
        hits = nli._search(idx, "Priya Nair paid 450 rupees for the Kindle book.")
        assert "bb-pay" in hits and "cc-other" not in hits
        assert nli._search(idx, "Zzyzx quuxblat wumpus.") == []
        assert nli._search(idx, "") == []
    finally:
        idx.close()


def test_the_search_keeps_every_plain_word_of_an_indonesian_statement():
    asked = []

    class Idx:
        def vocab(self, words):
            asked.extend(words)
            return None, {}

        def fts_top(self, query, limit):
            return []

    nli._search(Idx(), "Saya membaca buku tentang pembelajaran mesin di perpustakaan kampus")
    assert sorted(asked) == sorted(
        ["membaca", "buku", "pembelajaran", "mesin", "perpustakaan", "kampus"]
    )
