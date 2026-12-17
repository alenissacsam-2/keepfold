"""D8 §3.1 / §12.2 (cut by D-27): the night ledger. Its schema, no text in any column, a damaged
file moved aside and rebuilt from the events, the runs cap, forget and backup."""

import sqlite3
import zipfile
from contextlib import closing

import pytest

from keepfold import backup, forget, quarantine
from keepfold.events import EventLog, void_event
from keepfold.night import ledger
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
CANARY = "Zq canary 9x: my secret diary"  # text-shaped, so no column may take it as is
CHAT = "claude-code:C--Users-zqcanary9x-proj/6f1c"  # a transcript key naming a folder


@pytest.fixture(autouse=True)
def new_process(monkeypatch):
    monkeypatch.setattr(quarantine, "_CHECKED", set())
    monkeypatch.setattr(quarantine, "_STUCK", set())


def opened(root):
    return closing(ledger.Ledger(Vault(root)))


def raw(root) -> bytes:
    p = root / ledger.PATH
    return b"".join(f.read_bytes() for f in (p, p.with_name(p.name + "-wal")) if f.is_file())


def log(root, payload, key=None, source="night"):
    return EventLog(Vault(root)).append(
        session="import", kind="log", source=source, key=key, fields={"payload": payload}
    )


def test_schema_is_meta_items_runs_in_wal(root):
    with opened(root) as led:
        tables = {
            r[0] for r in led.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert tables == {"meta", "items", "runs"}  # no passes or days: 1.1 (D-27)
        for t, cols in ledger.COLS.items():
            assert [r[1] for r in led.db.execute(f"PRAGMA table_info({t})")] == cols
        assert led.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert led.db.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
        assert led.meta("schema") == ledger.SCHEMA
    assert (
        ledger.PATH in backup.DBS
        and forget.NIGHT == ledger.PATH
        and ledger.PATH in list(forget.DBS)
    )


def test_items_round_trip_and_states(root):
    with opened(root) as led:
        led.put(
            "extract",
            "lc-1",
            "failed",
            sig="123:45",
            hash="0123abcd0123abcd",
            tier=0,
            ext="t0.4",
            why=PermissionError("C:/Users/zq"),
            tries=2,
            retry_at=9.5,
            at=1.0,
        )
        led.put("import", CHAT, "done")
        assert led.get("extract", "lc-1") == {
            "pass": "extract",
            "item": "lc-1",
            "sig": "123:45",
            "hash": "0123abcd0123abcd",
            "tier": 0,
            "ext": "t0.4",
            "state": "failed",
            "why": "PermissionError",
            "tries": 2,
            "retry_at": 9.5,
            "at": 1.0,
        }
        assert led.get("import", CHAT)["item"] == ledger.key(CHAT) != CHAT
        assert [r["item"] for r in led.items("extract", "failed")] == ["lc-1"]
        assert led.items("extract", "done") == []
        for s in ledger.STATES:
            led.put("file", "lc-1", s)
            assert led.get("file", "lc-1")["state"] == s
        with pytest.raises(ValueError):
            led.put("file", "lc-1", "maybe")
    assert b"zqcanary9x" not in raw(root) and b"C:/Users" not in raw(root)


def test_a_canary_through_every_column_never_reaches_the_file(root):
    """Each write path given the canary either refuses it or keeps no text of it."""
    item = {
        "sig": None,
        "hash": None,
        "tier": None,
        "ext": None,
        "why": None,
        "tries": 0,
        "retry_at": None,
        "at": None,
    }
    with opened(root) as led:
        led.put("extract", CANARY, "done")  # a free string as an item: hashed
        assert led.get("extract", CANARY)["item"].startswith("k:")
        for col in item:
            with pytest.raises(ValueError):
                led.put("extract", "lc-1", "done", **{**item, col: CANARY})
        with pytest.raises(ValueError):
            led.put(CANARY, "lc-1", "done")  # the pass
        with pytest.raises(ValueError):
            led.put("extract", "lc-1", CANARY)  # the state
        run = {
            "pass_": "extract",
            "day": "2026-11-29",
            "started": 1.0,
            "ended": 2.0,
            "outcome": "ok",
            "counts": {"read": 3},
            "device": "cpu",
        }
        for col in run:
            with pytest.raises(ValueError):
                led.run(**{**run, col: CANARY})
        for counts in (
            {CANARY: 1},
            {"read": CANARY},
            {"read": True},
            {"read": 1.5},
            {"read": {"x": 1}},
            [CANARY],
        ):
            with pytest.raises(ValueError):
                led.run(**{**run, "counts": counts})
        led.run(**{**run, "outcome": ValueError(CANARY)})  # an exception: its type name only
        assert led.runs()[0]["outcome"] == "ValueError"
        for k, v in (
            (CANARY, 1),
            ("letter_seen", CANARY),
            ("legacy_rr10", {CANARY: 1}),
            ("legacy_rr10", {"accept": CANARY}),
        ):
            with pytest.raises(ValueError):
                led.set_meta(k, v)
        led.set_meta("legacy_rr10", {"accept": 3, "reject": 1})
        assert led.meta("legacy_rr10") == {"accept": 3, "reject": 1}
    assert b"canary" not in raw(root).lower()


def test_a_canary_in_the_events_never_reaches_a_rebuilt_ledger(root):
    log(
        root,
        {
            "kind": "chat_saved",
            "source": "claude-code",
            "chat_id": f"p/{CANARY}",
            "title": CANARY,
            "pages": ["lc-1"],
            "auto": True,
            "hash": CANARY,
        },
        source="imported",
    )
    log(
        root,
        {
            "kind": "filed",
            "items": [{"page": CANARY, "hubs": [CANARY], "prev": CANARY, "how": "sure"}],
        },
        key="night:file:a1",
    )
    log(
        root,
        {"kind": "linked", "items": [{"page": "lc-1", "add": [CANARY], "op": "add"}]},
        key=f"night:{CANARY}:a2",
    )  # a pass that is not a token: skipped
    with opened(root) as led:
        assert led.get("import", f"claude-code:p/{CANARY}")["hash"] is None
        assert led.get("file", CANARY)["state"] == "done"
    assert b"canary" not in raw(root).lower()


def history(root):
    """Events the rebuild reads: done and owner for each pass."""
    v = Vault(root)
    log(
        root,
        {
            "kind": "chat_saved",
            "source": "claude-code",
            "chat_id": "p/kept",
            "pages": ["lc-1"],
            "auto": True,
            "hash": "0123abcd0123abcd",
        },
        source="imported",
    )
    undone = log(
        root,
        {
            "kind": "chat_saved",
            "source": "codex",
            "chat_id": "p/undone",
            "pages": ["lc-2"],
            "auto": True,
            "hash": "89abcdef89abcdef",
        },
        source="imported",
    )
    void_event(EventLog(v), session="cli", event_id=undone["id"], reason="undo", source="self")
    log(
        root,
        {
            "kind": "filed",
            "items": [{"page": "page-a", "how": "sure"}, {"page": "page-b", "how": "sure"}],
        },
        key="night:file:0001",
    )
    night = log(
        root,
        {"kind": "linked", "items": [{"page": "page-c", "op": "add"}]},
        key="night:extract:0002",
    )
    void_event(EventLog(v), session="cli", event_id=night["id"], reason="undo", source="self")
    log(root, {"kind": "filed", "items": [{"page": "page-b", "how": "hand"}]}, source="self")
    log(
        root,
        {"kind": "filed", "items": [{"page": "page-d", "how": "sure"}]},
        key="night:file:0003",
        source="self",
    )  # not the night's own: marks nothing done


def states(led):
    return {(p, r["item"]): r["state"] for p in ("import", "file", "extract") for r in led.items(p)}


def test_a_new_ledger_is_built_from_the_events(root):
    history(root)
    with opened(root) as led:
        got = states(led)
    assert got == {
        ("import", ledger.key("claude-code:p/kept")): "done",
        ("import", ledger.key("codex:p/undone")): "owner",
        ("file", "page-a"): "done",
        ("file", "page-b"): "owner",
        ("extract", "page-c"): "owner",
    }
    with opened(root) as led:  # built once: later opens keep what the passes wrote
        led.forget(["page-a"])
    with opened(root) as led:
        assert led.get("file", "page-a") is None


def header(p):
    p.write_bytes(b"this is not a database" * 200)


def pages(p):  # page 1 fine, the rest overwritten: only quick_check sees it
    with closing(sqlite3.connect(p)) as con:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        size = con.execute("PRAGMA page_size").fetchone()[0]
    data = p.read_bytes()
    p.write_bytes(data[:size] + b"\xff" * (len(data) - size))


def columns(p):  # a table that is not the one the code makes
    with closing(sqlite3.connect(p)) as con:
        con.execute("DROP TABLE runs")
        con.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, text TEXT)")
        con.commit()


@pytest.mark.parametrize("damage", [header, pages, columns])
def test_a_damaged_ledger_is_moved_aside_and_rebuilt(root, monkeypatch, damage):
    history(root)
    with opened(root) as led:
        want = states(led)
        for i in range(300):  # pages past the first for `pages` to spoil
            led.put("extract", f"x-{i}", "todo", why="OSError")
        led.run("extract", "2026-11-29", 1, 2, "ok", {"read": 3})
    p = root / ledger.PATH
    for s in ("-wal", "-shm"):
        (root / f"{ledger.PATH}{s}").unlink(missing_ok=True)
    damage(p)
    monkeypatch.setattr(quarantine, "_CHECKED", set())  # a new process
    with opened(root) as led:
        assert states(led) == want and led.runs() == []
    (copy,) = quarantine.found(root)
    assert copy.name.startswith("night.sqlite.damaged-")


def test_runs_keep_the_newest_and_hold_ints(root, monkeypatch):
    assert ledger.RUNS_MAX == 5_000
    monkeypatch.setattr(ledger, "RUNS_MAX", 3)
    with opened(root) as led:
        ids = [
            led.run("file", "2026-11-29", float(i), i + 0.5, "ok", {"filed": i}) for i in range(5)
        ]
        led.run("extract", "2026-11-29", 9, None, None, {})
        got = led.runs("file")
        assert [r["id"] for r in got] == ids[-2:][::-1]  # the extract run is the third kept
        assert got[0]["counts"] == {"filed": 4} and len(led.runs()) == 3
        raw_counts = led.db.execute("SELECT counts FROM runs").fetchall()
    assert all(c == ("{}",) or c[0].startswith('{"filed":') for c in raw_counts)


def test_forget_of_a_page_drops_its_rows_and_its_chats(root):
    log(
        root,
        {
            "kind": "chat_saved",
            "source": "claude-code",
            "chat_id": "p/zz-chat",
            "pages": ["lc-1"],
            "auto": True,
            "hash": "0123abcd0123abcd",
        },
        source="imported",
    )
    with opened(root) as led:
        assert led.get("import", "claude-code:p/zz-chat")["state"] == "done"  # rebuilt
        led.put("file", "lc-1", "done")
        led.put("extract", "lc-1", "owner")
        led.put("extract", "lc-2", "done")
    chat_key = ledger.key("claude-code:p/zz-chat").encode()
    assert chat_key in raw(root) and b"lc-1" in raw(root)
    forget.forget(Vault(root), "lc-1")
    with opened(root) as led:
        assert led.get("file", "lc-1") is None and led.get("extract", "lc-1") is None
        assert led.get("import", "claude-code:p/zz-chat") is None
        assert led.get("extract", "lc-2")["state"] == "done"
    data = raw(root)  # compacted: no free page keeps the rows
    assert b"lc-1" not in data and chat_key not in data


def test_forget_without_a_ledger_makes_none(root):
    forget.forget(Vault(root), "lc-1")
    assert not (root / ledger.PATH).exists()


@pytest.mark.parametrize("private", [True, False])
def test_backup_holds_the_ledger(root, tmp_path, private):
    with opened(root) as led:
        led.put("file", "lc-2", "done")
        with zipfile.ZipFile(backup.backup(root, tmp_path / "zips", private=private)) as z:
            assert ledger.PATH in z.namelist()
            z.extract(ledger.PATH, tmp_path / "out")
    with closing(sqlite3.connect(tmp_path / "out" / ledger.PATH)) as con:
        assert ("file", "lc-2", "done") in con.execute("SELECT pass, item, state FROM items")
