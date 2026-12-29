"""PRIMEOPT: one EventLog view per prime (`events.pinned_view`) and the browsing search kept per
store generation. The output must be the one the unmemoised path gives."""

import shutil
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_visit_items import (
    ALL_ON,
    TITLES,
    config,
    make_items,
    ordinary,
    vault,  # noqa: F401
)

from keepfold import viewpin
from keepfold.browse import items, store
from keepfold.events import EventLog, pinned_view
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 11, 13, 6, 0, tzinfo=UTC)


@pytest.fixture
def log(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return EventLog(Vault(root))


def _touch(log, n):
    log.append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "touch", "topic": f"t{n}"}},
        now=NOW,
    )


def test_a_pinned_call_builds_one_view_and_the_same_events(log, monkeypatch):
    _touch(log, 0)
    plain = [dict(e) for e in log.view().events]
    builds = []
    real = EventLog._build_view
    monkeypatch.setattr(EventLog, "_build_view", lambda self, d: builds.append(d) or real(self, d))
    with pinned_view():
        views = [EventLog(log.vault).view() for _ in range(9)]
    assert len(builds) == 1 and all(v is views[0] for v in views)
    assert list(views[0].events) == plain


def test_an_append_inside_the_call_makes_a_new_view(log):
    _touch(log, 0)
    with pinned_view():
        before = log.view()
        _touch(log, 1)
        after = log.view()
        assert len(after.events) == len(before.events) + 1
        assert log.view() is after


def test_the_pin_ends_with_the_call(log):
    _touch(log, 0)
    with pinned_view():
        log.view()
    assert getattr(viewpin.PIN, "slot", None) is None
    n = len(log.view().events)
    # another process writes after the call: the next read sees it
    path = next((log.vault.root / "events").rglob("*.jsonl"))
    with open(path, "ab") as f:
        f.write(b"")
    _touch(log, 2)
    assert len(log.view().events) == n + 1


# ---- the browsing search kept per store state ----------------------------------------------


def _search(v, text="attention heads", **kw):
    return items.search(v, text, 10, switches=ALL_ON, **kw)


def _counted(monkeypatch):
    calls = []
    real = items._search_picks
    monkeypatch.setattr(items, "_search_picks", lambda *a, **kw: calls.append(a) or real(*a, **kw))
    return calls


def test_the_memoised_search_equals_the_fresh_one_and_runs_once(vault, monkeypatch):  # noqa: F811
    calls = _counted(monkeypatch)
    first = _search(vault)
    assert first and _search(vault) == first and len(calls) == 1
    items._PICKS.clear()
    assert _search(vault) == first and len(calls) == 2


def test_a_new_visit_is_found_at_once(vault, monkeypatch):  # noqa: F811
    calls = _counted(monkeypatch)
    before = _search(vault, "zebra anatomy")
    with closing(store.connect(vault)) as con, con:  # a visit from another browser profile
        row = con.execute("SELECT * FROM visits WHERE title LIKE 'Dear diary%'").fetchone()
        cols = [d[0] for d in con.execute("SELECT * FROM visits LIMIT 1").description]
        new = dict(zip(cols, row, strict=True)) | {
            "native": "extra1",
            "url": "https://example.com/zebra-lecture",
            "title": "Zebra anatomy lecture",
        }
        con.execute(
            f"INSERT INTO visits({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [new[c] for c in cols],
        )
        con.execute("DELETE FROM item_days")
    make_items(vault)
    after = _search(vault, "zebra anatomy")
    assert len(calls) == 2 and len(after) > len(before)


def test_a_setting_or_a_verdict_change_drops_the_kept_picks(vault, home, monkeypatch):  # noqa: F811
    calls = _counted(monkeypatch)
    assert items.search(vault, "attention heads", 10, viewer="mcp") == []
    config(home, "browse:\n  visible_to_claude: true\n")
    ordinary(vault, TITLES)
    got = items.search(vault, "attention heads", 10, viewer="mcp")
    assert [p["title"] for p in got] == ["Attention heads explained"] and len(calls) == 2
    config(home, "browse:\n  visible_to_claude: false\n")
    assert items.search(vault, "attention heads", 10, viewer="mcp") == []
