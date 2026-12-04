"""Search is fast every time (docs/design/v12/SPEED-BASELINE-3DEC.md's top 5): no page embedded
inside a search, the snapshot saved once its phon rows were folded again, folds kept per index
generation, one query vector per text, and the model kept while the app's window is open."""

import json
import shutil
import threading
from pathlib import Path

import pytest
from conftest import FakeEmbed, note

from keepfold import index as index_mod
from keepfold import semantic, translit
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
Q = semantic.QUERY_PREFIX + "vehicle"


@pytest.fixture
def vault(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    note(r, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor basics.")
    note(r, "notes/pasta.md", "title: Pasta\n", "# Pasta\n\nThe vehicle was late.")
    return Vault(r)


def test_a_search_embeds_no_page_and_the_background_fill_does(vault, monkeypatch):
    monkeypatch.setattr(semantic, "FILL_LATER", True)
    idx = Index(vault, Catalog.load(vault))
    fake = FakeEmbed()
    started = []
    real, real_fill, go = semantic.fill_later, semantic._fill, threading.Event()
    monkeypatch.setattr(semantic, "fill_later", lambda *a: started.append(real(*a)))
    # the fill thread waits for the checks below, or it may embed pages before they run
    monkeypatch.setattr(semantic, "_fill", lambda *a: go.wait(10) and real_fill(*a))
    hits = semantic.recall(idx, "vehicle", fake, hops=0)
    assert fake.texts == [Q]  # the query only: no page embedded while the user waits
    assert {h["match"] for h in hits} == {"keyword"} and "pasta" in [h["id"] for h in hits]
    go.set()
    started[0].join(10)  # the fill thread embeds the missing chunks and saves them
    fake.texts.clear()
    hits = semantic.recall(idx, "vehicle", fake, hops=0)
    assert fake.texts == [Q]
    assert hits[0]["id"] == "engines" and hits[0]["match"] == "similar"
    assert len(started) == 1  # nothing missing now: no second fill
    # nothing changed: the same stack, with no walk over the pages
    assert semantic.search_vectors(idx, fake, 4) is semantic.search_vectors(idx, fake, 4)


def test_a_snapshot_without_phon_rows_is_saved_with_them_once(vault, monkeypatch):
    Index(vault, Catalog.load(vault)).save_snapshot()
    snap = json.loads((vault.root / index_mod.SNAPSHOT).read_text("utf-8"))
    del snap["phon"]  # as 0.8.0 wrote it
    (vault.root / index_mod.SNAPSHOT).write_text(json.dumps(snap), "utf-8")
    real, calls = translit.columns, []
    monkeypatch.setattr(translit, "columns", lambda *a: calls.append(a) or real(*a))
    idx = Index(vault, Catalog.load(vault))
    assert idx._parsed == 0 < len(calls)  # fewer than SNAPSHOT_MIN files, saved all the same
    assert json.loads((vault.root / index_mod.SNAPSHOT).read_text("utf-8"))["phon"]["rows"]
    calls.clear()
    Index(vault, Catalog.load(vault))
    assert calls == []  # the next process folds nothing


def test_folds_over_the_pages_are_kept_until_a_page_changes(vault):
    idx = Index(vault, Catalog.load(vault))
    made = []
    assert idx.memo("x", lambda: made.append(1) or len(made)) == 1
    assert idx.memo("x", lambda: made.append(1) or len(made)) == 1
    pages = semantic._pages(idx)
    assert semantic._pages(idx) is pages and semantic.older_versions(idx) is \
        semantic.older_versions(idx)
    note(vault.root, "notes/new.md", "title: New\n", "# New\n\nfresh")
    idx.refresh()  # _add: a new generation
    assert idx.memo("x", lambda: made.append(1) or len(made)) == 2
    assert "new" in semantic._pages(idx) and "new" not in pages


def test_a_query_vector_is_made_once_per_model_and_text(monkeypatch):
    monkeypatch.setattr(semantic, "QUERY_LRU", 2)
    fake = FakeEmbed()
    a = semantic.query_vector(fake, Q)
    assert semantic.query_vector(fake, Q) is a and fake.texts == [Q]
    assert not a.flags.writeable  # shared by every caller
    other = FakeEmbed()  # another model: its own vector
    semantic.query_vector(other, Q)
    assert other.texts == [Q]
    semantic.query_vector(fake, "b")
    semantic.query_vector(fake, "c")  # the LRU holds 2: Q's of `fake` went first
    semantic.query_vector(fake, Q)
    assert fake.texts == [Q, "b", "c", Q]


def test_a_skipped_rescan_still_finds_a_page_this_process_wrote(vault, monkeypatch):
    from keepfold import mcp_server
    monkeypatch.setattr(mcp_server, "RESCAN_S", 60.0)
    srv = Keepfold(vault)
    srv._refresh_index()
    note(vault.root, "notes/outside.md", "title: Outside\n", "# Outside\n\nzebraword")
    srv._refresh_index()  # within RESCAN_S and nothing written through Keepfold: skipped
    assert "outside" not in srv.index._notes
    vault.create_note("note", "inside", {"title": "Inside"}, "# Inside\n\nquokkaword\n")
    srv._refresh_index()  # a write through this process rescans at once
    assert {"inside", "outside"} <= set(srv.index._notes)
    assert [h["id"] for h in srv.index.find("quokkaword")] == ["inside"]


def test_the_open_app_window_keeps_the_model(monkeypatch):
    monkeypatch.setattr(semantic, "HOLD", True)
    calls = []
    monkeypatch.setattr(semantic, "drop_idle", lambda now=None: calls.append(now) or [])
    assert semantic.idle_pass() == [] and calls == []
    monkeypatch.setattr(semantic, "HOLD", False)
    semantic.idle_pass()
    assert calls == [None]
