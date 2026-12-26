"""P0-04 sync correctness: a late device is complete after one round, deletions travel and stay
recoverable, a clock that runs behind cannot drop an event, an undo is not undone by a peer's copy,
and the relay holds no device name. Temp homes and relay folders only."""

import json
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from sync_world import commit, edit, event_ids, log_event, pages, pair
from typer.testing import CliRunner

from keepfold import devicekeys as dk
from keepfold.cli import app
from keepfold.events import EventLog, live
from keepfold.session import SessionManager
from keepfold.sync import engine, relay
from keepfold.vault import Vault


@pytest.fixture
def w(tmp_path, root):
    """A and B paired over a vault with one committed page `zebra`."""
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, "# Zebra\n\nstripes\n")
    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    return world


def has(w, who, page_id) -> bool:
    return w.vault(who).path_for("note", page_id).is_file()


def make_note(w, who, page_id) -> None:
    with w.on(who):
        w.vault(who).create_note("note", page_id, {"title": page_id}, f"# {page_id}\n\ntext\n")


# ---- (1) a device that joins late is complete after one round -----------------------------------


def test_a_device_whose_snapshot_missed_a_bundle_is_complete_after_one_round(w):
    make_note(w, "b", "bee")
    ev = None
    with w.on("b"):
        ev = log_event(w.vault("b"), "bees")
    list_file = w.relay / relay.LIST_FILE
    before = list_file.read_text("utf-8")
    w.add("c", "Tablet")  # A approves C: the copy C holds does not have B's page
    after = list_file.read_text("utf-8")
    list_file.write_text(before, "utf-8")  # B has not seen the new list yet
    assert w.sync("b").sent == 1  # so this bundle is sealed to A and B only
    list_file.write_text(after, "utf-8")
    assert not has(w, "c", "bee")
    w.sync("a")
    r = w.sync("b")  # B now finds C on the list: it sends everything to C
    assert r.sent >= 1 and not r.problems
    got = w.sync("c")
    assert not got.problems and has(w, "c", "bee") and has(w, "c", "zebra")
    assert ev["id"] in event_ids(w.paths["c"])
    w.sync("a")
    for who in "abc":
        assert has(w, who, "bee")
    again = w.sync("b")
    assert again.sent == 0  # the catch-up happens once


def test_a_device_that_was_given_a_copy_needs_no_catch_up(w):
    make_note(w, "a", "ant")
    w.add("c", "Tablet")  # the approval sends the pages and then the copy
    assert w.sync("a").sent == 0
    assert has(w, "c", "ant")


# ---- (2) deletions travel and can be recovered --------------------------------------------------


def test_a_deleted_page_is_deleted_on_the_other_device_and_stays_in_its_history(w):
    path_b = w.vault("b").path_for("note", "zebra")
    rel = path_b.relative_to(w.paths["b"]).as_posix()
    with w.on("a"):
        w.vault("a").remove(w.vault("a").path_for("note", "zebra"))
    assert w.sync("a").sent == 1
    r = w.sync("b")
    assert r.deleted == 1 and not path_b.exists()
    shown = subprocess.run(
        ["git", "-C", str(w.paths["b"]), "log", "--format=%H", "--", rel],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert len(shown) >= 2  # the commit that took it out, and the one that had it
    old = subprocess.run(
        ["git", "-C", str(w.paths["b"]), "show", f"{shown[1]}:{rel}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "stripes" in old
    assert w.sync("b").sent == 0 and w.sync("a").applied == 0  # no echo back


def test_a_page_edited_on_the_other_device_survives_a_deletion(w):
    with w.on("a"):
        w.vault("a").remove(w.vault("a").path_for("note", "zebra"))
    with w.on("b"):
        edit(w.vault("b"), "note", "zebra", lambda t: t + "kept\n")
    w.sync("a")
    r = w.sync("b")
    assert r.deleted == 0 and has(w, "b", "zebra")
    w.sync("b")
    w.sync("a")
    assert "kept" in w.vault("a").path_for("note", "zebra").read_text("utf-8")


# ---- (3) the clock never puts a new event before a merged one -----------------------------------


def test_an_event_from_a_clock_one_hour_behind_still_travels(w):
    with w.on("a"):
        EventLog(w.vault("a")).append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch", "topic": "ahead"}},
            now=datetime.now(UTC) + timedelta(hours=1),
        )
    w.sync("a")
    w.sync("b")
    with w.on("b"):
        mine = log_event(w.vault("b"), "behind")
        newest = max(e["ts"] for e in EventLog(w.vault("b")).iter_events())
    assert mine["ts"] == newest  # stamped after the merged event, not an hour before it
    assert w.sync("b").sent == 1
    w.sync("a")
    assert mine["id"] in event_ids(w.paths["a"])


def test_a_log_far_in_the_future_does_not_move_the_clock(w):
    with w.on("a"):
        far = datetime.now(UTC) + timedelta(days=30)
        EventLog(w.vault("a")).append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch", "topic": "far"}},
            now=far,
        )
        mine = log_event(w.vault("a"), "now")
    assert datetime.strptime(mine["ts"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) < far


@pytest.mark.parametrize(
    ("ahead", "held"), [(timedelta(minutes=50), False), (timedelta(hours=2), True)]
)
def test_an_incoming_event_over_the_hour_limit_is_held_back(w, ahead, held):
    with w.on("a"):
        ev = EventLog(w.vault("a")).append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch", "topic": "soon"}},
            now=datetime.now(UTC) + ahead,
        )
    w.sync("a")
    r = w.sync("b")
    if held:
        assert r.problems and "clock_ahead" in r.problems[0] and "the hour allowed" in r.problems[0]
    else:
        assert not r.problems
    assert (ev["id"] in event_ids(w.paths["b"])) is not held


def test_an_incoming_event_more_than_a_day_ahead_is_held_back(w):
    with w.on("a"):
        far = EventLog(w.vault("a")).append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch", "topic": "far"}},
            now=datetime.now(UTC) + timedelta(hours=30),
        )
        w.vault("a").create_note("note", "late", {"title": "Late"}, "# Late\n")
    w.sync("a")
    r = w.sync("b")
    assert r.applied == 0 and r.problems and "clock_ahead" in r.problems[0]
    assert far["id"] not in event_ids(w.paths["b"]) and not has(w, "b", "late")
    assert w.sync("b").problems  # still waiting, nothing lost


# ---- (4) an undo is not undone by a peer's copy -------------------------------------------------


def _session_with_event(w, who) -> tuple[str, str]:
    """A closed session on `who` that logged one event; (session id, event id)."""
    mgr = SessionManager(w.vault(who))
    s = mgr.start()
    ev = mgr.log.append(
        session=s.id,
        kind="log",
        source="self",
        fields={"payload": {"kind": "touch", "topic": "to undo"}},
    )
    mgr.note("logged", "zebra")
    assert mgr.close()["commit"]
    return s.id, ev["id"]


def test_undo_with_a_peer_voids_the_events_instead_of_deleting_them(w):
    with w.on("a"):
        sid, eid = _session_with_event(w, "a")
    w.sync("a")
    w.sync("b")
    assert eid in event_ids(w.paths["b"])
    with w.on("a"):
        out = CliRunner().invoke(app, ["undo", sid, "--vault", str(w.paths["a"])])
        assert out.exit_code == 0, out.output
    assert eid in event_ids(w.paths["a"])  # still in the file: a peer's copy cannot bring it back
    w.sync("a")
    w.sync("b")
    w.sync("a")
    for who in "ab":
        with w.on(who):
            events = list(EventLog(w.vault(who)).iter_events())
        assert eid in {e["id"] for e in events}
        assert eid not in {e["id"] for e in live(events)}  # voided on both
        assert event_ids(w.paths[who]).count(eid) == 1


def test_undo_with_no_peer_still_deletes_the_events(tmp_path, root):
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, "# Zebra\n")
    commit(root)
    mgr = SessionManager(Vault(root))
    s = mgr.start()
    ev = mgr.log.append(
        session=s.id,
        kind="log",
        source="self",
        fields={"payload": {"kind": "touch", "topic": "x"}},
    )
    mgr.note("logged", "zebra")
    assert mgr.close()["commit"]
    out = CliRunner().invoke(app, ["undo", s.id, "--vault", str(root)])
    assert out.exit_code == 0, out.output
    assert ev["id"] not in event_ids(root)


# ---- (5) the relay holds no device name ---------------------------------------------------------


def test_the_relay_holds_no_device_name(w):
    w.sync("a")
    w.sync("b")
    blobs = [p.read_bytes() for p in w.relay.rglob("*") if p.is_file()]
    assert blobs
    for name in (b"Laptop", b"Phone"):
        assert not any(name in b for b in blobs)
    listed = json.loads((w.relay / relay.LIST_FILE).read_text("utf-8"))["records"]
    assert all(r["name"].startswith("device-") for r in listed)


def test_a_late_device_is_not_a_conflict(w):
    make_note(w, "a", "ant")
    w.add("c", "Tablet")
    w.sync("a")
    w.sync("b")
    w.sync("c")
    assert not [p for p in pages(w.paths["c"]) if "sync-conflict" in p]


# ---- (5) a device whose clock was once far ahead: the way out ------------------------------------


def _far_event(w, topic, ahead=timedelta(days=400, hours=1)) -> dict:
    with w.on("a"):
        return EventLog(w.vault("a")).append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch", "topic": topic}},
            now=datetime.now(UTC) + ahead,
        )


def _kid(w, who) -> str:
    with w.on(who):
        return dk.enrolled_kid(w.vault(who))


def _accept_clock(w, kid, *extra):
    args = ["sync", "accept-clock", kid, "--folder", str(w.relay)]
    with w.on("b"):
        return CliRunner().invoke(app, [*args, "--vault", str(w.paths["b"]), *extra])


def test_a_held_bundle_names_the_device_how_far_ahead_and_the_command(w):
    far = _far_event(w, "far")
    w.sync("a")
    problem = w.sync("b").problems[0]
    a = _kid(w, "a")
    assert f"({a})" in problem and "400 days" in problem
    assert f"keepfold sync accept-clock {a}" in problem
    with w.on("b"):
        row = next(d for d in engine.status(w.vault("b"), w.relay)["devices"] if d["kid"] == a)
    assert row["clock_ahead"]["seq"] == 1 and "400 days" in row["clock_ahead"]["text"]
    assert far["id"] not in event_ids(w.paths["b"])


def test_accept_clock_applies_the_held_bundles_and_keeps_the_stamps(w):
    far = _far_event(w, "far")
    w.sync("a")
    assert w.sync("b").problems
    out = _accept_clock(w, _kid(w, "a"))
    assert out.exit_code == 0, out.output
    with w.on("b"):
        got = {e["id"]: e for e in EventLog(w.vault("b")).iter_events()}
    assert got[far["id"]] == far  # id, ts and day exactly as the sender stamped them
    assert not w.sync("b").problems


def test_accept_clock_is_one_shot_a_later_far_bundle_is_held_again(w):
    _far_event(w, "far")
    w.sync("a")
    w.sync("b")
    assert _accept_clock(w, _kid(w, "a")).exit_code == 0
    later = _far_event(w, "later", timedelta(days=500, hours=1))
    w.sync("a")
    r = w.sync("b")
    assert r.problems and "clock_ahead" in r.problems[0]
    assert later["id"] not in event_ids(w.paths["b"])
    assert _accept_clock(w, _kid(w, "a")).exit_code == 0
    assert later["id"] in event_ids(w.paths["b"])


def test_accept_clock_with_nothing_held_says_so(w):
    out = _accept_clock(w, _kid(w, "a"))
    assert out.exit_code == 1 and "not_held" in out.output


def test_accept_clock_json_and_unknown_device(w):
    _far_event(w, "far")
    w.sync("a")
    w.sync("b")
    out = _accept_clock(w, _kid(w, "a"), "--json")
    assert json.loads(out.output)["accepted_through"] == 1
    assert _accept_clock(w, "0" * 16).exit_code == 1
