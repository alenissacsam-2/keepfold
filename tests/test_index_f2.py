"""F2: the snapshot's readers read the index store (read-only), forget scrubs the store and the
vector files in place, `keepfold index rebuild` brings a deleted store back, doctor reports the
store's mode."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from conftest import FakeEmbed, note
from test_brain_host import ping, run_thread
from typer.testing import CliRunner

from keepfold import (
    brain_client,
    brain_host,
    doctor,
    forget,
    index_ro,
    index_store,
    prime_hook,
    semantic,
)
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
SRC = Path(__file__).resolve().parent.parent / "src" / "keepfold"
PHRASE = "zqxforgetphrase"


def _raw(root: Path) -> dict[str, int]:
    """File -> how many times PHRASE sits in its bytes, for every file of the cache registry:
    index.db, its -wal and -shm, index.db.bad-*, vectors/*.f32 and *.f16."""
    return {p.name: p.read_bytes().lower().count(PHRASE.encode()) for p in forget.cache_files(root)}


def _project(root: Path, name: str = "keepfold-app") -> None:
    note(
        root,
        f"projects/{name}.md",
        f"id: {name}\ntitle: Keepfold app\nkind: project\n",
        "# Keepfold app\n\nThe quarterly roadmap for the learner model.\n",
    )


def _cold(root: Path) -> None:
    """A process that never opened the store: the folder's open store closed and forgotten."""
    index_store.release_root(root)


def test_hook_cold_reads_store_readonly(root):
    _project(root)
    v = Vault(root)
    Index(v, Catalog.load(v))  # a server run: the store holds the pages
    _cold(root)
    kf = root / ".keepfold"
    before = {
        p.name: p.read_bytes()
        for p in kf.iterdir()
        if p.is_file() and p.name in ("index.db", "index-snapshot.json")
    }
    got = prime_hook._related(v, "quarterly roadmap learner model", str(root), None)
    assert [i for i, _ in got] == ["keepfold-app"]
    # read-only: the file is as it was, a write through the connection is refused, and no
    # snapshot was made for the hook
    assert {n: (kf / n).read_bytes() for n in before} == before
    assert not (kf / "index-snapshot.json").exists()
    con = index_ro.connect(root)
    assert con is not None
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        con.execute("DELETE FROM pages")
    con.close()


def test_hook_reads_nothing_without_a_store(root):
    """No store file: no rows, and the hook never builds one."""
    _project(root)
    v = Vault(root)
    assert not (root / ".keepfold" / "index.db").exists()
    assert prime_hook._related(v, "quarterly roadmap learner model", str(root), None) == []
    assert index_ro.pages(root) == []
    assert not (root / ".keepfold" / "index.db").exists()


def test_the_readers_see_private_pages_as_markers_only(root):
    note(
        root,
        "projects/secret.md",
        "id: secret\ntitle: Secret\nkind: project\nprivate: true\n",
        "# Secret\n\nquarterly roadmap\n",
    )
    v = Vault(root)
    Index(v, Catalog.load(v))
    _cold(root)
    assert index_ro.pages(root, ("project",)) == []
    (row,) = index_ro.pages(root, ("project",), markers=True)
    assert row.marker and row.body == "" and row.fields == {"private": True}


def test_index_ro_constants_match_the_store():
    assert (index_ro.DB_FILE, index_ro.FORMAT) == (index_store.DB_FILE, index_store.FORMAT)


def test_no_snapshot_readers():
    """No core module reads index-snapshot.json: the name appears only where the file is
    deleted (forget, index rebuild), skipped (backup), imported once (the store), or still
    written for ee's team spaces until brief H (index.py)."""
    allowed = {
        "cachedir.py",  # the cache registry: where a vault's snapshot would live
        "index/consts.py",
        "index/__init__.py",  # type-only re-export of the consts names (TYPE_CHECKING block)
        "index/view.py",
        "index_store/sync.py",
        "index_admin.py",
        "backup/planning.py",
        "forget/stores.py",
        "forget/sweep.py",
    }
    named = {
        p.relative_to(SRC).as_posix()
        for p in SRC.rglob("*.py")
        if "index-snapshot" in (t := p.read_text(encoding="utf-8"))
        or "SNAPSHOT" in t
        or "save_snapshot" in t
    }
    # sync/ names SNAPSHOT for the sealed vault copy a new device gets, not the index snapshot
    named_core = {n for n in named if not n.startswith("sync/")}
    assert named_core <= allowed, named - allowed
    # and no hook or reader goes through the Index's snapshot calls
    for name in (
        "prime_hook.py",
        "delta.py",
        "loop_eval.py",
        "mcp_server.py",
        "tools/engine.py",
        "tools/served.py",
        "tools/keepfold.py",
        "brain_mcp.py",
    ):
        assert "snapshot_path" not in (SRC / name).read_text(encoding="utf-8")
    for path in (SRC / "dashboard").glob("*.py"):
        assert "snapshot_path" not in path.read_text(encoding="utf-8")


def _forget_setup(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(
        root,
        "notes/phrase-page.md",
        "id: phrase-page\ntitle: Gadget notes\n",
        f"# Gadget notes\n\nthe {PHRASE} gizmo is in the cupboard {PHRASE}\n",
    )
    note(
        root,
        "notes/keep-page.md",
        "id: keep-page\ntitle: Weather\n",
        "# Weather\n\nit rains in the evening\n",
    )
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    semantic.vectors(idx, FakeEmbed(), 4)
    return v, idx


def test_forget_scrubs_store_and_vectors_with_live_brain(root, monkeypatch):
    """A brain (here a thread of this process, as the daemon would be) holds the store and the
    vector map; forget asks it to let go (the `compact` op), then the phrase is in no byte of
    index.db, its -wal, a quarantined copy or a vector file (A2)."""
    v, idx = _forget_setup(root, monkeypatch)
    kf = root / ".keepfold"
    assert list((kf / "vectors").glob("*.f32")), "the vector map was built"
    assert sum(_raw(root).values()) > 0, "the store holds the phrase before the forget"
    (kf / "index.db.bad-1700000000").write_bytes(
        (kf / "index.db").read_bytes() + f" {PHRASE}".encode()
    )  # a quarantined copy
    asked, real = [], brain_host.compact_op

    def spy(r):
        handler = real(r)

        async def counted(conn, req):
            asked.append(1)
            await handler(conn, req)

        return counted

    monkeypatch.setattr(brain_host, "compact_op", spy)
    t, _ = run_thread(root, idle_s=30)  # the brain: its own thread, the daemon's code
    try:
        assert ping(root, 10) is not None
        pin = idx._store.db  # the brain's reader: a read transaction left open pins WAL frames
        pin.execute("BEGIN")
        pin.execute("SELECT count(*) FROM pages").fetchall()
        out = forget.forget(v, "phrase-page")
    finally:
        with brain_client.connect(root) as c:
            c.request({"op": "yield"})
        t.join(10)
    assert asked, "forget asked the brain to compact"
    assert out["removed"]["page"] == 1
    assert out["removed"].get("index_store") == 1
    left = _raw(root)
    assert sum(left.values()) == 0, left
    assert "index.db.bad-1700000000" not in left  # deleted, not scrubbed
    assert not list(kf.glob("index.db.bad-*"))
    # the other page is still found: the store was scrubbed in place, not lost
    v2 = Vault(root)
    assert "keep-page" in [h["id"] for h in Index(v2, Catalog.load(v2)).find("weather")]


def test_forget_scrubs_a_restored_page_through_the_ledger(root, monkeypatch):
    """the ledger drops a page that comes back (a restore, another device's sync); the
    store is level with the files again and holds none of it."""
    v, idx = _forget_setup(root, monkeypatch)
    page = root / "notes" / "phrase-page.md"
    text = page.read_text(encoding="utf-8")
    forget.forget(v, "phrase-page")
    assert sum(_raw(root).values()) == 0
    page.write_text(text, encoding="utf-8")  # the page is back (a restored backup)
    Index(Vault(root), Catalog.load(Vault(root)))  # a view of it: the store holds the phrase
    assert sum(_raw(root).values()) > 0
    out = forget.reapply(Vault(root))
    assert out.get("page") == 1
    assert not page.exists()
    assert sum(_raw(root).values()) == 0, _raw(root)


def test_a_finish_without_a_store_builds_none_unless_the_receipt_needs_one(root):
    """A restore's re-apply and a browse forget have nothing to scrub in a vault that never had
    a store: none is built (at 50k pages a build is minutes); a page forget builds one, so its
    receipt can name the pages that still mention the text."""
    v = Vault(root)
    db = root / ".keepfold" / "index.db"
    assert not db.exists()
    store = forget._finish(v, mark=False, full=True, build=False)["index"]
    store.release()
    assert not db.exists()
    forget._finish(v, mark=False)["index"].release()
    assert db.is_file()


def test_index_rebuild_command(root, monkeypatch):
    note(
        root,
        "notes/rebuild-page.md",
        "id: rebuild-page\ntitle: Rebuild\n",
        "# Rebuild\n\nwalruses sing at dawn\n",
    )
    v = Vault(root)
    Index(v, Catalog.load(v))
    _cold(root)
    kf = root / ".keepfold"
    (kf / "index-snapshot.json").write_text("{}", encoding="utf-8")  # an old cache
    for suffix in ("", "-wal", "-shm"):
        (kf / f"index.db{suffix}").unlink(missing_ok=True)  # the store is gone
    assert not (kf / "index.db").exists()
    res = CliRunner().invoke(app, ["index", "rebuild", "--vault", str(root)])
    assert res.exit_code == 0, res.output
    assert "search index built again" in res.output
    assert (kf / "index.db").is_file() and not (kf / "index-snapshot.json").exists()
    v2 = Vault(root)
    assert "rebuild-page" in [h["id"] for h in Index(v2, Catalog.load(v2)).find("walruses")]
    # again over a store that exists (with a quarantined copy): the copy goes, the pages stay
    (kf / "index.db.bad-1700000000").write_bytes(b"x")
    res = CliRunner().invoke(app, ["index", "rebuild", "--vault", str(root), "--vectors"])
    assert res.exit_code == 0, res.output
    assert not list(kf.glob("index.db.bad-*")) and "vector files made again" in res.output


def test_doctor_network_folder_warning(root, monkeypatch):
    rows = doctor.check_index_store(root)
    assert rows[0][0] == "PASS" and "on disk" in rows[0][2]
    monkeypatch.setattr(index_store, "network_reason", lambda r: "a network drive")
    status, name, detail, fix = doctor.check_index_store(root)[0]
    assert status == "WARN" and name == "Search index store"
    assert "memory" in detail and "network drive" in detail and "local" in fix
    monkeypatch.setattr(index_store, "network_reason", lambda r: None)
    monkeypatch.setenv("KEEPFOLD_INDEX", "memory")  # the owner's own choice: no warning
    assert doctor.check_index_store(root)[0][0] == "PASS"


def test_doctor_deep_and_leftovers(root, monkeypatch):
    v, idx = _forget_setup(root, monkeypatch)
    kf = root / ".keepfold"
    (kf / "index.db.bad-1700000000").write_bytes(b"x")
    (kf / "vectors" / "vectors-77.f16").write_bytes(b"\0\0")  # an old-layout file
    (kf / "vectors" / "vectors-77.f32").write_bytes(b"\0\0")  # a generation no store uses
    rows = doctor.check_index_store(root, deep=True)
    names = {r[1]: r for r in rows}
    assert names["Search index integrity"][0] == "PASS"
    assert names["Copies of a damaged search index"][0] == "WARN"
    assert (
        names["Old vector files"][0] == "WARN"
        and "vectors-77.f16" in names["Old vector files"][2]
        and "vectors-77.f32" in names["Old vector files"][2]
    )
    res = CliRunner().invoke(app, ["doctor", "--deep", "--vault", str(root)])
    assert "Search index store" in res.output and "Search index integrity" in res.output
