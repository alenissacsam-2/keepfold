"""R71 gate "brain warm init + first find": a core built beside another one on the same vault
reuses the store's scan while it is fresh (and never past RESCAN_S), the proxy's start imports
neither logging nor importlib.metadata, and the store's rowid map follows a write in place."""

import shutil
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import pytest
from conftest import note

from keepfold import brain_proto, mcp_server
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.index_store import IndexStore
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
# "within RESCAN_S" for any stall of a loaded runner: a 60 s window ran out once on Windows CI
# (a second core scanned, scans == [1, 1]), and the test then saw the outside page
WITHIN = 3600.0


@pytest.fixture
def vault(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    return Vault(r)


@pytest.fixture
def scans(monkeypatch, vault):
    """The stat scans this vault's store runs, counted. Not another vault's: IndexStore._scan is
    patched on the class, and a scan of any other store in the process (a build or scan thread a
    test before this one left running) would count too, which failed the "scans once" tests on
    a loaded box."""
    seen: list[int] = []
    real = IndexStore._scan

    def counted(self):
        if self.vault.root == vault.root:
            seen.append(1)
        return real(self)

    monkeypatch.setattr(IndexStore, "_scan", counted)
    return seen


def test_a_second_core_within_rescan_s_does_not_scan_again(vault, monkeypatch, scans):
    monkeypatch.setattr(mcp_server, "RESCAN_S", WITHIN)
    first = Keepfold(vault)
    first.index  # noqa: B018  (a build at a time: two at once would both scan)
    second = Keepfold(vault)
    second.index  # noqa: B018
    assert len(scans) == 1
    second._refresh_index()
    first._refresh_index()
    assert len(scans) == 1


def test_scans_counts_only_the_scans_of_its_own_vault(vault, scans, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(FIXTURE, other)
    Index(Vault(other), Catalog.load(Vault(other)))  # builds, so scans, a store of another vault
    assert scans == []
    Index(vault, Catalog.load(vault))
    assert len(scans) == 1


def test_a_second_core_scans_once_the_scan_is_older_than_rescan_s(vault, monkeypatch, scans):
    monkeypatch.setattr(mcp_server, "RESCAN_S", WITHIN)
    first = Keepfold(vault)
    first.index  # noqa: B018
    outside = note(vault.root, "notes/outside.md", "title: Outside\n", "# Outside\n\nzebraword")
    second = Keepfold(vault)
    second.index  # noqa: B018
    assert "outside" not in second.index._notes  # an outside edit may wait RESCAN_S
    monkeypatch.setattr(mcp_server, "RESCAN_S", 0.0)
    second._refresh_index()
    assert "outside" in second.index._notes and outside.is_file()
    assert len(scans) == 2


def test_a_page_another_client_wrote_shows_at_once(vault, monkeypatch, scans):
    monkeypatch.setattr(mcp_server, "RESCAN_S", WITHIN)
    writer = Keepfold(vault)
    writer.index  # noqa: B018
    reader = Keepfold(vault)
    reader.index  # noqa: B018
    vault.create_note("note", "inside", {"title": "Inside"}, "# Inside\n\nquokkaword\n")
    reader._refresh_index()  # a write through this process rescans, whichever core asks
    assert [h["id"] for h in reader.index.find("quokkaword")] == ["inside"]
    assert len(scans) == 2


def test_a_core_settles_its_own_view_without_a_scan(vault, monkeypatch, scans):
    monkeypatch.setattr(mcp_server, "RESCAN_S", WITHIN)
    core = Keepfold(vault)
    core.index  # noqa: B018
    calls = []
    real = Index.refresh
    monkeypatch.setattr(
        Index, "refresh", lambda self, scan=True: calls.append(scan) or real(self, scan)
    )
    core._refresh_index()
    assert calls == []  # nothing changed: no refresh at all
    core.over_mcp = True  # the first tool call over MCP: this view's hides may change
    core._refresh_index()
    core._refresh_index()
    assert calls == [False] and len(scans) == 1


def test_dist_version_is_importlib_s(monkeypatch):
    assert brain_proto.dist_version("keepfold") == version("keepfold")
    monkeypatch.setattr(sys, "path", [])  # nothing to scan: importlib's own way, and its error
    brain_proto._VERSIONS.clear()
    with pytest.raises(PackageNotFoundError):
        brain_proto.dist_version("keepfold")


def test_the_proxy_start_imports_neither_logging_nor_importlib_metadata():
    code = (
        "import sys; from keepfold import taint, migrate, mcp_proxy; "
        "print(sorted({'logging', 'importlib.metadata'} & set(sys.modules)))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


def test_the_rowid_map_follows_a_write_and_a_drop_in_place(vault):
    store = IndexStore.open(vault)
    idx = Index(vault, mcp_server.Catalog.load(vault))
    ids = store.rowid_ids()
    assert len(ids) == store.count(open_only=False)
    vault.create_note("note", "fresh", {"title": "Fresh"}, "# Fresh\n\nbody\n")
    idx.refresh()
    same = store.rowid_ids()
    assert same is ids  # updated in place, not read again
    rid = store.db.execute("SELECT rowid FROM pages WHERE id = 'fresh'").fetchone()[0]
    assert same[rid] == "fresh"
    assert dict(store.db.execute("SELECT rowid, id FROM pages")) == dict(same)
    store._drop_page("notes/fresh.md")
    assert store.rowid_ids() is ids and rid not in ids
    assert dict(store.db.execute("SELECT rowid, id FROM pages")) == dict(ids)


def test_the_hidden_words_are_read_once_and_follow_an_edit_at_once(vault, monkeypatch):
    from keepfold import packs

    calls = []
    real = packs._hidden_patterns
    monkeypatch.setattr(packs, "_hidden_patterns", lambda v, c: calls.append(1) or real(v, c))
    first = packs._hidden_words(vault)
    assert any(p.search("my secret-diary") for p in first)
    assert packs._hidden_words(vault) == first and len(calls) == 1  # the next client reads none
    note(vault.root, "concepts/quiet-topic.md", "private: true\n", "# Quiet topic")
    assert any(p.search("a quiet-topic line") for p in packs._hidden_words(vault))
    assert len(calls) == 2  # an edit of a concept, from outside too, is not missed


def test_a_clients_seen_mark_is_written_once_for_all_cores_of_a_process(vault, monkeypatch):
    monkeypatch.setattr(mcp_server, "_SEEN_AT", {})
    first, second = Keepfold(vault), Keepfold(vault)
    writes = []
    real = Vault.write_text
    monkeypatch.setattr(
        Vault,
        "write_text",
        lambda self, p, t, *a, **k: writes.append(p) or real(self, p, t, *a, **k),
    )
    first._seen("some-app")
    second._seen("some-app")
    assert len(writes) == 1


def test_seen_marks_stop_at_64_new_names_and_the_memory_stays_bounded(vault, monkeypatch):
    monkeypatch.setattr(mcp_server, "_SEEN_AT", {})
    core = Keepfold(vault)
    for i in range(80):
        core._seen(f"app number {i}")
    folder = vault.root / mcp_server.SEEN
    assert len(list(folder.iterdir())) == mcp_server.SEEN_NAMES
    before = (folder / "app-number-0.txt").stat().st_mtime_ns
    mcp_server._SEEN_AT.clear()
    core._seen("app number 0")  # a name already there keeps updating
    assert (folder / "app-number-0.txt").stat().st_mtime_ns >= before
    assert len(list(folder.iterdir())) == mcp_server.SEEN_NAMES
    for i in range(mcp_server.SEEN_KEYS + 5):
        core._seen(f"more {i}")
    assert len(mcp_server._SEEN_AT) <= mcp_server.SEEN_KEYS + 1
