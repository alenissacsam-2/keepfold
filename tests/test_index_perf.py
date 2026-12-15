"""Spec 1 (docs/design/v5-research/REVIEW-1005.md §4): bulk edits that leave no stale rows,
a second start that parses nothing (the store, since R71) and serving before the index is
built. Synthetic vaults only."""

import shutil
import time
from pathlib import Path

import anyio
import pytest
from mcp import Client

from keepfold import mcp_server, planner
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.index_store import IndexStore
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


def page(i: int, word: str = "oldword", mention: bool = True) -> str:
    body = f"# Page {i}\n\nText {word} n{i}.\n" + (f"See [[r-{i + 2}]].\n" if mention else "")
    return f'---\ntitle: "Page {i}"\nrelated: ["[[r-{i + 1}]]"]\n---\n{body}'


def make_vault(tmp_path, n: int) -> Path:
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    (root / "resources").mkdir()
    for i in range(n):
        (root / "resources" / f"r-{i}.md").write_text(page(i), encoding="utf-8")
    return root


def build(root: Path) -> Index:
    v = Vault(root)
    return Index(v, Catalog.load(v))


def rows(idx: Index, sql: str) -> list:
    return sorted(idx.db.execute(sql).fetchall())


def count(idx: Index, match: str) -> int:
    return idx.db.execute("SELECT count(*) FROM fts WHERE fts MATCH ?", (match,)).fetchone()[0]


@pytest.fixture
def parses(monkeypatch):
    calls: list[str] = []
    real = IndexStore._read  # every page the store parses, whoever reads its file

    def counted(self, path, kind, data):
        calls.append(path.stem)
        return real(self, path, kind, data)

    monkeypatch.setattr(IndexStore, "_read", counted)
    return calls


def edit(root: Path, ids, **kw) -> None:
    for i in ids:
        (root / "resources" / f"r-{i}.md").write_text(page(i, **kw), encoding="utf-8")


# ---- 4.1 bulk edits ---------------------------------------------------------------


def test_bulk_edit_leaves_no_stale_rows(tmp_path):
    root = make_vault(tmp_path, 200)
    idx = build(root)
    edited = range(50, 100)
    edit(root, edited, word="newword", mention=False)
    idx.refresh()
    assert count(idx, "oldword") == 150 and count(idx, "newword") == 50
    assert {h["id"] for h in idx.find("newword")} <= {f"r-{i}" for i in edited}
    total = len(list((root / "resources").glob("*.md"))) + 12  # + vault_mini's 12 notes
    assert idx.db.execute("SELECT count(*) FROM fts").fetchone()[0] == total - 1  # 1 private
    assert idx.db.execute("SELECT count(*) FROM nodes").fetchone()[0] == total - 1
    synthetic = idx.db.execute(
        "SELECT type, count(*) FROM edges WHERE src LIKE 'r-%' GROUP BY type"
    ).fetchall()
    assert dict(synthetic) == {"related": 200, "mentions": 150}


# ---- 4.2 snapshot ---------------------------------------------------------------


def test_a_second_start_parses_nothing(tmp_path, parses):
    root = make_vault(tmp_path, 60)
    first = build(root)
    assert len(parses) >= 60 and (root / ".keepfold" / "index.db").is_file()
    first._store.release()  # a new process: the file is opened again
    parses.clear()
    second = build(root)
    assert parses == []
    assert second._notes == first._notes
    for sql in (
        "SELECT * FROM nodes",
        "SELECT * FROM edges",
        "SELECT id, kind, title, aliases, headings, body FROM fts",
    ):
        assert rows(second, sql) == rows(first, sql)
    for q in ("oldword", "two pointers", "page 7", "sum"):
        assert second.find(q) == first.find(q)


def test_a_start_from_the_snapshot_reads_no_mistake_again(tmp_path, monkeypatch):
    # planner.hidden takes the mistakes the index just added, not a second walk of mistakes/
    # (that parsed every mistake's YAML on each start: 60 at 5k notes, about 0.4 s)
    root = make_vault(tmp_path, 60)  # enough parses that the build saves its snapshot
    cat = Catalog.load(Vault(root))
    build(root)
    vault_mod._PARSED.clear()  # a new process: no in-memory parse cache
    kinds, real = [], Vault._parse
    monkeypatch.setattr(Vault, "_parse", lambda self, p, k: (kinds.append(k), real(self, p, k))[1])
    Index(Vault(root), cat)
    assert kinds == []


def test_the_index_hides_the_mistakes_the_walk_hides(tmp_path):
    root = make_vault(tmp_path, 20)
    area = root / "areas" / "dsa.arrays.md"  # its concepts' mistake dsa.off-by-one is hidden
    area.write_text(
        area.read_text(encoding="utf-8").replace('domain: "dsa"', 'domain: "dsa"\nprivate: true'),
        encoding="utf-8",
    )
    (root / "mistakes" / "m-own.md").write_text(
        '---\ntitle: "Own"\nprivate: true\n---\n# Own\n', encoding="utf-8"
    )
    for _ in range(2):  # a fresh build, then a start from the snapshot
        vault_mod._PARSED.clear()
        idx, v = build(root), Vault(root)
        assert {"dsa.off-by-one", "m-own"} <= planner.hidden(v, Catalog.load(v)) <= idx._private


def test_store_changed_deleted_new_and_private(tmp_path, parses):
    root = make_vault(tmp_path, 60)
    area = root / "areas" / "dsa.arrays.md"  # a private area hides its concepts
    area.write_text(
        area.read_text(encoding="utf-8").replace('domain: "dsa"', 'domain: "dsa"\nprivate: true'),
        encoding="utf-8",
    )
    (root / "resources" / "secret.md").write_text(
        '---\ntitle: "Secret"\nprivate: true\n---\n# Secret\n\nhiddenword\n', encoding="utf-8"
    )
    build(root)
    st = build(root)._store
    assert st.marked()["secret"] == 1 and st.marked()["dsa.arrays"] == 1  # own private
    assert st.marked()["two-pointers"] == 2  # private by inheritance
    assert "hiddenword" not in repr(st.rows())

    edit(root, [5], word="newword")
    (root / "resources" / "r-6.md").unlink()
    (root / "resources" / "fresh.md").write_text("# Fresh\n\nfreshword\n", encoding="utf-8")
    parses.clear()
    idx = build(root)
    # only the changed and the new page are parsed, and the pages a hidden marker holds that
    # the sync settles again (dsa.off-by-one is a mistake about the hidden concepts: OQ-22)
    assert (
        {"fresh", "r-5"}
        <= set(parses)
        <= {"fresh", "r-5", "arrays-basics", "two-pointers", "dsa.off-by-one"}
    )
    assert [h["id"] for h in idx.find("newword")] == ["r-5"]
    assert [h["id"] for h in idx.find("freshword")] == ["fresh"]
    assert "r-6" not in idx._notes and not idx.find("n6")
    assert idx.find("hiddenword") == [] and "secret" in idx._private
    assert {"dsa.arrays", "two-pointers", "arrays-basics", "dsa.off-by-one"} <= idx._private
    assert "two-pointers" not in [h["id"] for h in idx.find("two pointers")]
    assert "dsa.arrays" in idx._flagged

    # lifting the area's flag brings its concepts back in full
    area.write_text(
        area.read_text(encoding="utf-8").replace("private: true\n", ""), encoding="utf-8"
    )
    idx.refresh()
    assert [h["id"] for h in idx.find("two pointers")][0] == "two-pointers"
    assert "secret" in idx._private


# ---- 4.3 serve before the index is built ------------------------------------------


def slow_index(monkeypatch, seconds: float) -> None:
    real = Index.__init__

    def init(self, *a, **k):
        time.sleep(seconds)
        real(self, *a, **k)

    monkeypatch.setattr(Index, "__init__", init)


def call_find(server):
    async def main():
        async with Client(server) as client:
            r = await client.call_tool("keepfold_find", {"query": "two pointers"})
            return r.structured_content

    return anyio.run(main)


@pytest.mark.perf  # a 0.5 s budget: under -n auto the machine is busy
def test_server_answers_before_index_is_built(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    mcp_server.build_server(Vault(root))  # first start: catalog sync writes its stamp
    slow_index(monkeypatch, 2)
    t = time.perf_counter()
    server = mcp_server.build_server(Vault(root))
    assert time.perf_counter() - t < 0.5
    out = call_find(server)
    assert out["hits"][0]["id"] == "two-pointers", out


def test_tool_times_out_while_indexing(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    slow_index(monkeypatch, 6)  # wide margin: under -n load the client can take over 2 s to connect
    monkeypatch.setattr(mcp_server, "READY_WAIT", 0.1)
    out = call_find(mcp_server.build_server(Vault(root)))
    assert out["error"] == "vault_locked" and "still indexing" in out["message"]
    assert out["next"]
