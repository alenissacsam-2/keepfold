"""The shell's Home data: counts, recent pages, due count and status dots from a fixture vault,
read-only, with note text kept clean of control characters (tui/data.py, index_ro.py)."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import note

from keepfold import index_ro, index_store
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.tui import data
from keepfold.vault import Vault

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
BAD = r"Roadmap \e[31mred\e[0m \u202eevil \u009b2J"  # YAML escapes: ESC, bidi override, CSI


@pytest.fixture
def built(root):
    """The fixture vault plus two project pages (one private, one with a hostile title), its
    store built, then forgotten as by a process that never opened it."""
    note(
        root, "projects/hostile.md", f'id: hostile\ntitle: "{BAD}"\nkind: project\n', "# H\n\nbody"
    )
    note(
        root, "projects/secret.md", "id: secret\ntitle: Secret\nkind: project\nprivate: true\n", "x"
    )
    v = Vault(root)
    Index(v, Catalog.load(v))
    index_store.release_root(root)
    return root


def _files(root):
    """Every file's (mtime, size) but the store's -wal/-shm, which SQLite makes for a read."""
    return {
        str(p.relative_to(root)): (p.stat().st_mtime_ns, p.stat().st_size)
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts and not p.name.endswith(("-wal", "-shm"))
    }


def test_home_shape_and_counts(built):
    got = data.home(built, NOW)
    assert set(got) == {
        "counts",
        "pages",
        "changed_since_yesterday",
        "recent",
        "due",
        "due_titles",
        "status",
    }
    assert got["counts"] == dict(sorted(index_ro.counts(built).items()))
    assert got["pages"] == sum(got["counts"].values()) == index_ro.summary(built)[0]
    assert got["counts"]["project"] == 1  # the private page is not counted
    assert isinstance(got["due"], int)
    assert set(got["status"]) == {"brain", "index", "ai_apps"}
    assert got["status"]["index"] == {"state": "ready", "pages": got["pages"]}
    assert got["status"]["brain"] == {"running": False, "pid": None}
    json.dumps(got)  # plain data only


def test_recent_is_newest_first_open_pages_only(built):
    now = datetime.now(UTC)
    got = data.home(built, now)
    assert len(got["recent"]) == data.RECENT
    assert [r["mtime_ns"] for r in got["recent"]] == sorted(
        (r["mtime_ns"] for r in got["recent"]), reverse=True
    )
    assert "secret" not in {r["id"] for r in got["recent"]}
    assert "secret" not in {i for i, *_ in index_ro.recent(built, 500)}
    assert set(got["recent"][0]) == {"id", "kind", "title", "mtime_ns"}
    # every page of the fixture was just written: all changed in the last day, none 2 days on
    assert got["changed_since_yesterday"] == got["pages"]
    assert data.home(built, now + timedelta(days=2))["changed_since_yesterday"] == 0


def test_hostile_titles_leave_the_dict_clean(built, monkeypatch):
    monkeypatch.setattr(data, "RECENT", 500)
    got = data.home(built, datetime.now(UTC))
    (raw,) = [r for r in index_ro.recent(built, 500) if r[0] == "hostile"]
    assert "\x1b" in raw[2]  # the store holds the raw title ...
    (shown,) = [r for r in got["recent"] if r["id"] == "hostile"]
    assert shown["title"] == "Roadmap [31mred[0m evil 2J"  # ... the dict has the ESC bytes gone
    text = json.dumps(got, ensure_ascii=False)
    assert not any(bad in text for bad in ("\x1b", "\u202e", "\u009b"))


def test_home_writes_nothing(built):
    before = _files(built)
    data.home(built, NOW)
    assert _files(built) == before


def test_no_store_gives_empty_data_and_builds_none(root):
    got = data.home(root, NOW)
    assert got["counts"] == {} and got["pages"] == 0 and got["recent"] == []
    assert got["changed_since_yesterday"] == 0
    assert got["status"]["index"] == {"state": "absent", "pages": None}
    assert not (root / ".keepfold" / "index.db").exists()


def test_index_ro_page_counts_and_private(built):
    got = index_ro.page(built, "hostile")
    assert got and got["kind"] == "project" and "body" in got["body"] and got["links"] == 0
    assert index_ro.page(built, "secret") is None  # a private page never leaves the store
    assert index_ro.page(built, "no-such-page") is None


def test_index_ro_readers_on_a_vault_with_no_store(root):
    assert index_ro.counts(root) == {} and index_ro.recent(root) == []
    assert index_ro.changed_since(root, 0) == 0 and index_ro.page(root, "x") is None
    assert not (root / ".keepfold" / "index.db").exists()


def test_tui_data_json_has_the_stable_keys(built):
    from typer.testing import CliRunner

    from keepfold.cli import app

    r = CliRunner().invoke(app, ["tui-data", "--json", "--vault", str(built)])
    assert r.exit_code == 0, r.output
    got = json.loads(r.stdout)  # stdout is the one document
    assert list(got) == [
        "counts",
        "pages",
        "changed_since_yesterday",
        "recent",
        "due",
        "due_titles",
        "status",
    ]
    assert got["pages"] == index_ro.summary(built)[0] and set(got["recent"][0]) == {
        "id", "kind", "title", "mtime_ns"
    }  # fmt: skip
    assert "tui-data" not in CliRunner().invoke(app, ["--help"]).output  # hidden


def test_tui_data_with_no_vault_exits_3(monkeypatch):
    from typer.testing import CliRunner

    from keepfold.cli import app

    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    r = CliRunner().invoke(app, ["tui-data", "--json"])
    assert r.exit_code == 3 and "keepfold setup" in r.output
