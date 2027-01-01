"""L15 (X7.1, X7.8): two paired devices, B's clock skewed, then a week with no sync. Zero lost or
duplicated events, the same folds on both, every conflicting page surfaced and none overwritten.
The clock is simulated by shifting `eventclock`'s `datetime.now`; temp homes and relay only."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sync_world import commit, edit, event_ids, log_event, pages, pair

from keepfold import devicekeys as dk
from keepfold import eventclock, forget, sync_resolve
from keepfold.events import EventLog
from keepfold.levels import replay
from keepfold.sync import engine, evtail
from keepfold.sync import pages as sync_pages
from keepfold.vault import Vault

TODAY = "2099-01-01"  # after every stamp, so both folds read the same day
TS = "%Y-%m-%dT%H:%M:%SZ"
SECTIONS = "".join(f"## S{i}\n- item {i}\n\n" for i in range(6))


@contextmanager
def shifted(monkeypatch, delta: timedelta):
    """The server clock runs `delta` from the real one (stamping and the clock check alike)."""
    real = datetime

    class Skewed(datetime):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + delta

    monkeypatch.setattr(eventclock, "datetime", Skewed)
    try:
        yield
    finally:
        monkeypatch.setattr(eventclock, "datetime", real)


@pytest.fixture
def w(tmp_path, root):
    v = Vault(root)
    for pid in ("zebra", "other", "mine", "both"):
        v.create_note("note", pid, {"title": pid}, f"# {pid}\n\n{SECTIONS}")
    commit(root)
    world = pair(tmp_path / "world", root)
    commit(world.paths["b"])
    world.start = {e["id"] for who in "ab" for e in raw(world, who)}  # join's own bookkeeping
    return world


def grade(w, who, n, verdict="correct") -> list[dict]:
    """`n` graded answers by `who`, stamped by its own (maybe skewed) clock."""
    with w.on(who):
        return [
            EventLog(w.vault(who)).append(
                session="cli",
                kind="grade",
                source="tutor",
                fields={"object": "concept:zebra", "verdict": verdict, "question": f"{who}{i}"},
            )
            for i in range(n)
        ]


def raw(w, who) -> list[dict]:
    skip = getattr(w, "start", set())  # B's join writes two format events A never has: not scenario
    with w.on(who):
        return [e for e in EventLog(w.vault(who)).iter_events() if e["id"] not in skip]


def fold_of(w, who) -> str:
    with w.on(who):
        states, mistakes = replay(w.vault(who), TODAY)
    return repr(sorted((k, repr(v)) for k, v in {**states, **mistakes}.items()))


def rounds(w):
    for who in ("a", "b", "a", "b"):
        w.sync(who)


def assert_same_world(w, sent):
    for who in "ab":
        got = event_ids(w.paths[who])
        assert len(got) == len(set(got)), "a duplicated event"
        assert {e["id"] for e in sent} <= set(got), "a lost event"
    ra, rb = raw(w, "a"), raw(w, "b")
    assert [e["id"] for e in ra] == [e["id"] for e in rb]
    assert ra == rb
    assert "zebra" in fold_of(w, "a") and fold_of(w, "a") == fold_of(w, "b")


def test_a_clock_three_hours_behind_loses_nothing_and_keeps_the_senders_stamps(w, monkeypatch):
    sent = grade(w, "a", 3)
    with shifted(monkeypatch, timedelta(hours=-3)):
        sent += grade(w, "b", 3, "wrong")
    with w.on("b"):
        edit(w.vault("b"), "note", "mine", lambda t: t + "b was here\n")
    with w.on("a"):
        edit(w.vault("a"), "note", "other", lambda t: t + "a was here\n")
    rounds(w)
    assert_same_world(w, sent)
    got = {e["id"]: e for e in raw(w, "a")}
    assert all(got[e["id"]] == e for e in sent)  # id, ts and day exactly as the sender stamped them
    assert datetime.strptime(sent[-1]["ts"], TS).replace(tzinfo=UTC) < datetime.now(
        UTC
    ) - timedelta(hours=2)
    assert pages(w.paths["a"]) == pages(w.paths["b"])
    mine = grade(w, "a", 1)[0]  # a later event is never stamped before the merged ones
    assert mine["ts"] >= max(e["ts"] for e in sent)


@pytest.mark.parametrize("field", ["ts", "day", "id", "source", "grader"])
def test_tool_input_cannot_set_a_server_stamped_field(w, field):
    with w.on("b"), pytest.raises(Exception) as err:
        EventLog(w.vault("b")).append(
            session="cli",
            kind="grade",
            source="tutor",
            fields={"object": "concept:zebra", "verdict": "correct", field: "2001-01-01"},
        )
    assert err.value is not None
    assert not any(e.get("ts", "").startswith("2001") for e in raw(w, "b"))


def test_a_clock_two_days_ahead_is_held_loudly_then_arrives_whole(w, monkeypatch):
    sent = grade(w, "a", 2)
    with shifted(monkeypatch, timedelta(days=2)):
        sent += grade(w, "b", 2, "wrong")
    w.sync("b")
    first = w.sync("a")
    assert first.problems and "clock_ahead" in first.problems[0]  # surfaced, not dropped
    with w.on("a"):
        held = next(d["kid"] for d in dk.devices(w.vault("a")) if d["kid"] in first.problems[0])
        engine.accept_clock(w.vault("a"), held, w.relay)
    rounds(w)
    assert not w.sync("a").problems and not w.sync("b").problems
    assert_same_world(w, sent)
    got = {e["id"]: e for e in raw(w, "a")}
    assert all(got[e["id"]] == e for e in sent)


def test_a_week_apart_surfaces_every_conflicting_page_and_overwrites_nothing(w, monkeypatch):
    sent = []
    for day in range(1, 8):  # no sync all week; both devices log
        with shifted(monkeypatch, timedelta(days=day)):
            sent += grade(w, "a", 1) + grade(w, "b", 1, "wrong")
    with w.on("a"):
        edit(w.vault("a"), "note", "zebra", lambda t: t.replace("item 2", "A two"))
        edit(w.vault("a"), "note", "both", lambda t: t.replace("# both\n", "# both\n\nfrom a\n"))
        edit(w.vault("a"), "note", "other", lambda t: t + "a only\n")
    with w.on("b"):
        edit(w.vault("b"), "note", "zebra", lambda t: t.replace("item 2", "B two"))
        edit(w.vault("b"), "note", "both", lambda t: t + "from b\n")
        edit(w.vault("b"), "note", "mine", lambda t: t + "b only\n")
    with shifted(monkeypatch, timedelta(days=7)):  # the week is over: both come back online
        rounds(w)
    assert_same_world(w, sent)
    for who, mine, theirs in (("a", "A two", "B two"), ("b", "B two", "A two")):
        root = w.paths[who]
        copies = [p for p in pages(root) if "sync-conflict" in p]
        assert len(copies) == 1 and "zebra" in copies[0], copies  # the one real clash is surfaced
        merged = w.vault(who).path_for("note", "both").read_text("utf-8")
        assert "from a" in merged and "from b" in merged  # the clean one merged itself
        assert mine in w.vault(who).path_for("note", "zebra").read_text("utf-8")  # own text kept
        assert any(theirs in (root / c).read_text("utf-8") for c in copies)
        assert not any("<<<<<<<" in (root / p).read_text("utf-8") for p in pages(root))
    assert "a only" in w.vault("b").path_for("note", "other").read_text("utf-8")
    assert "b only" in w.vault("a").path_for("note", "mine").read_text("utf-8")
    # the resolve path: the real clash stays listed and nothing is lost
    with w.on("a"):
        commit(w.paths["a"])
        plan = {i["copy"].rpartition("/")[2]: i["action"] for i in sync_resolve.plan(w.vault("a"))}
        assert list(plan.values()) == ["conflict"], plan
        out = sync_resolve.resolve(w.vault("a"))
    assert out["counts"]["conflict"] == 1
    assert "A two" in w.vault("a").path_for("note", "zebra").read_text("utf-8")


@pytest.mark.parametrize("tag", ["6176483", "22993FE"])
def test_a_conflict_copy_never_travels_as_a_page(w, tag):
    """A copy's signer tag of seven digits made its name a valid page id (flaked on CI about one
    run in 27): it went to the other device as a second copy of the one clash."""
    zebra = w.vault("a").path_for("note", "zebra")
    sync_pages._write_copy(
        w.vault("a"), zebra, "their text\n", tag, datetime(2026, 12, 28, tzinfo=UTC)
    )
    rounds(w)
    assert [p for p in pages(w.paths["a"]) if "sync-conflict" in p] != []
    assert [p for p in pages(w.paths["b"]) if "sync-conflict" in p] == []


def test_a_forget_sweep_that_rewrites_the_log_sends_nothing_twice_and_loses_nothing(w):
    with w.on("a"):
        log_event(w.vault("a"), "Royal Enfield Hunter")
    rounds(w)
    assert w.sync("a").sent == 0 and w.sync("b").sent == 0  # settled
    with w.on("a"):
        forget.forget(w.vault("a"), "mine", also=("Royal Enfield Hunter",))  # rewrites the file
    w.sync("a")  # the forget's own ledger event and page go out here
    assert w.sync("a").sent == 0, "an event repeated after the rewrite"
    sent = grade(w, "a", 1) + grade(w, "b", 1)
    rounds(w)
    assert_same_world(w, sent)


def test_marks_follow_the_files_append_order_and_read_a_lost_mark_whole(root, tmp_path):
    v = Vault(root)
    log = EventLog(v)
    # a fixed December stamp keeps all four events in events/2026/12 whatever today's date is
    first = [
        log.append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch", "topic": f"t{i}"}},
            now=datetime(2026, 12, 20, tzinfo=UTC),
        )["id"]
        for i in range(3)
    ]
    fresh, marks = evtail.read(v, None)
    assert set(first) <= fresh  # no marks: every line is new
    assert evtail.read(v, marks) == (set(), marks)
    late = log.append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "touch", "topic": "x"}},
        now=datetime(2026, 12, 1, tzinfo=UTC),  # stamped long before the others
    )
    got, marks2 = evtail.read(v, marks)
    assert got == {late["id"]}  # a stamp below every earlier one is still new
    path = root / "events" / "2026" / "12" / "cli.jsonl"
    path.write_text(path.read_text("utf-8").replace("t1", "scrubbed"), "utf-8")  # same lines
    assert evtail.read(v, marks2)[0] == set()
    path.write_text("".join(path.read_text("utf-8").splitlines(True)[:2]), "utf-8")  # last id gone
    gone, _ = evtail.read(v, marks2)
    assert gone == set(first[:2])
