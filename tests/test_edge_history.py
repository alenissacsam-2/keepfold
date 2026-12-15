"""R60 G4: the night pass `edges` logs the typed frontmatter edges as events (an add or a drop,
50 an event), and `edges_as_of` folds those events back to the links Keepfold knew on a day.
Nothing here is stored beside the events; body [[links]] and private pages stay out."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import events, note

from keepfold import edge_history as eh
from keepfold import forget, undo
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.night import passes, record
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

D1 = datetime(2026, 12, 1, 12, tzinfo=UTC)
D2 = D1 + timedelta(days=1)
D3 = D1 + timedelta(days=2)
FAR = 10**12  # a monotonic deadline that never comes


def tick(r, now=D1, until=FAR):
    return eh.run(SimpleNamespace(root=r), until, now=now)


def edge_events(r):
    return [e for e in events(r) if (e.get("payload") or {}).get("kind") == "edges"]


def items(r):
    return [it for e in edge_events(r) for it in e["payload"]["items"]]


def page(r, id, **edges):
    """notes/<id>.md with these typed edges; a target with no page yet gets a bare one (an
    edge is logged only to a page that is there)."""
    for t in {t for v in edges.values() for t in v}:
        if not (r / "notes" / f"{t}.md").exists():
            note(r, f"notes/{t}.md", f'id: "{t}"\ntitle: "{t}"\n', f"body of {t}")
    fm = f'id: "{id}"\ntitle: "{id}"\n'
    for k, v in edges.items():
        fm += f"{k}: [" + ", ".join(f'"[[{t}]]"' for t in v) + "]\n"
    return note(r, f"notes/{id}.md", fm, f"body of {id}")


def now_edges(r):
    idx = Index(Vault(r), Catalog.load(Vault(r)))
    try:
        return eh.current(idx)
    finally:
        idx.close()


def test_pass_registered():
    assert "edges" in passes._passes
    from keepfold.night import health

    assert health.PASSES["edges"] == "Link history"


def test_first_run_logs_baseline(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-two"], covers=["aa-three"])
    page(r, "aa-two", parent=["aa-one"])
    want = now_edges(r)
    assert ("aa-one", "aa-two", "related") in want and len(want) >= 3
    out = tick(r)
    evs = edge_events(r)
    assert evs and all(e["payload"]["baseline"] is True for e in evs)
    assert all(e["source"] == "night" and e["session"] == "import" for e in evs)
    assert {(i["src"], i["dst"], i["type"]) for i in items(r)} == want
    assert {i["op"] for i in items(r)} == {"add"}
    assert out["added"] == len(want) and out["dropped"] == 0


def test_baseline_is_closed_by_its_last_batch(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-two"])
    tick(r, D1)
    assert any(e["payload"].get("done") for e in edge_events(r))
    page(r, "aa-one", related=["aa-two", "aa-three"])
    tick(r, D2)
    last = edge_events(r)[-1]["payload"]
    assert "baseline" not in last and last["items"][0]["op"] == "add"


def test_an_empty_first_run_still_closes_the_baseline(root_plain):
    r = root_plain
    for p in r.rglob("*.md"):  # a vault with no typed edge yet
        if ".keepfold" not in p.parts:
            p.unlink()
    assert not now_edges(r)
    out = tick(r, D1)
    assert [e["payload"] for e in edge_events(r)] == [
        {"kind": "edges", "items": [], "baseline": True, "done": True}
    ]
    assert out == {"added": 0, "dropped": 0, "left": 0}
    page(r, "aa-one", related=["aa-two"])
    tick(r, D2)
    assert "baseline" not in edge_events(r)[-1]["payload"]
    n = len(events(r))
    tick(r, D3)
    assert len(events(r)) == n


def test_diff_logs_add_and_drop(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-two"])
    tick(r, D1)
    n = len(edge_events(r))
    page(r, "aa-one", related=["aa-three"])
    out = tick(r, D2)
    new = items(r)[-2:]
    assert sorted((i["op"], i["dst"]) for i in new) == [("add", "aa-three"), ("drop", "aa-two")]
    assert len(edge_events(r)) == n + 1 and out["added"] == 1 and out["dropped"] == 1


def test_no_change_no_event(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-two"])
    tick(r, D1)
    n = len(events(r))
    out = tick(r, D2)
    assert len(events(r)) == n and out["added"] == out["dropped"] == 0


def test_mentions_not_logged(root_plain):
    r = root_plain
    note(r, "notes/aa-body.md", 'id: "aa-body"\ntitle: "Body"\n', "see [[aa-other]] and [[aa-x]]")
    tick(r)
    assert all(i["type"] != "mentions" for i in items(r))
    assert not any(i["src"] == "aa-body" for i in items(r))


def test_private_page_edges_not_logged(root_plain):
    r = root_plain
    note(
        r,
        "notes/aa-priv.md",
        'id: "aa-priv"\ntitle: "P"\nprivate: true\nrelated: ["[[aa-two]]"]\n',
        "x",
    )
    page(r, "aa-open", related=["aa-priv", "aa-two"])
    tick(r)
    got = items(r)
    assert not any("aa-priv" in (i["src"], i["dst"]) for i in got)
    assert ("aa-open", "aa-two", "related") in {(i["src"], i["dst"], i["type"]) for i in got}
    raw = json.dumps(edge_events(r))
    assert "aa-priv" not in raw


def test_a_re_added_edge_is_logged_again(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-two"])
    tick(r, D1)
    page(r, "aa-one")
    tick(r, D2)
    page(r, "aa-one", related=["aa-two"])
    tick(r, D3)
    e, k = events(r), ("aa-one", "aa-two", "related")
    assert [k in eh.edges_as_of(e, d) for d in ("2026-12-01", "2026-12-02", "2026-12-03")] == [
        True,
        False,
        True,
    ]


def ev(id, day, items, kind="edges", ts=None):
    return {
        "id": id,
        "ts": ts or f"{day}T10:00:00Z",
        "day": day,
        "kind": "log",
        "payload": {"kind": kind, "items": items},
    }


def it(op, s="aa-s", d="aa-d", t="related"):
    return {"op": op, "src": s, "dst": d, "type": t}


def test_edges_as_of_fold():
    e = [
        ev("e1", "2026-12-02", [it("add")]),
        ev("e2", "2026-12-04", [it("drop")]),
        ev("e3", "2026-12-06", [it("add")]),
    ]
    k = ("aa-s", "aa-d", "related")
    assert eh.edges_as_of(e, "2026-12-01") == set()  # before the add
    assert eh.edges_as_of(e, "2026-12-02") == {k}  # the day itself counts
    assert eh.edges_as_of(e, "2026-12-04") == set()  # a drop removes it
    assert eh.edges_as_of(e, "2026-12-09") == {k}
    voided = [
        *e,
        {"id": "v", "ts": "2026-12-07T00:00:00Z", "day": "2026-12-07", "kind": "void", "ref": "e2"},
    ]
    assert eh.edges_as_of(voided, "2026-12-05") == {k}  # a void is ignored: the drop never was
    other = [ev("x", "2026-12-02", [it("add")], kind="touch")]
    assert eh.edges_as_of(other, "2026-12-09") == set()  # other payload kinds are not edges


def test_edges_as_of_skips_malformed_and_forgotten_items():
    bad = [
        it("add"),
        {"op": "add", "src": "[forgotten]", "dst": "aa-d", "type": "related"},
        {"op": "zap", "src": "aa-s", "dst": "aa-d", "type": "x"},
        {"op": "add"},
        "junk",
    ]
    assert eh.edges_as_of([ev("e1", "2026-12-02", bad)], "2026-12-09") == {
        ("aa-s", "aa-d", "related")
    }


def test_events_come_through_the_event_log_with_server_stamps(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-two"])
    tick(r)
    e = edge_events(r)[0]
    assert e["id"] and e["ts"] and e["day"] and e["source"] == "night"
    assert e["key"].startswith("night:edges:")
    assert EventLog(Vault(r)).has_key(e["key"])


def test_batches_of_fifty(root_plain):
    r = root_plain
    page(r, "aa-big", related=[f"aa-t{i:03d}" for i in range(120)])
    total = len(now_edges(r))
    tick(r)
    sizes = [len(e["payload"]["items"]) for e in edge_events(r)]
    assert sum(sizes) == total and set(sizes[:-1]) == {50} and 0 < sizes[-1] <= 50
    flags = [bool(e["payload"].get("done")) for e in edge_events(r)]
    assert flags == [False] * (len(sizes) - 1) + [True]


def test_pass_respects_deadline(root_plain, monkeypatch):
    r = root_plain
    page(r, "aa-big", related=[f"aa-t{i:03d}" for i in range(120)])
    total = len(now_edges(r))
    out = tick(r, until=0)  # the deadline is past: no batch starts
    assert edge_events(r) == [] and out["left"] == total
    clock = iter([0.0, 1.0])  # the first batch starts in time, the second does not
    monkeypatch.setattr(eh, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    out = tick(r, until=0.5)
    monkeypatch.undo()
    assert len(edge_events(r)) == 1 and out["left"] == total - 50
    assert not edge_events(r)[0]["payload"].get("done")
    tick(r)  # the next tick resumes: the rest, still baseline, the last one closes it
    got = edge_events(r)
    assert all(e["payload"]["baseline"] is True for e in got) and got[-1]["payload"]["done"]
    assert sum(len(e["payload"]["items"]) for e in got) == total
    assert len({(i["src"], i["dst"], i["type"]) for i in items(r)}) == total


def test_forget_sweeps_edge_event_ids(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-gone"])
    page(r, "aa-gone", related=["aa-two"])
    tick(r)
    assert "aa-gone" in json.dumps(edge_events(r))
    forget.forget(Vault(r), "aa-gone")
    for p in (r / "events").rglob("*.jsonl"):
        assert "aa-gone" not in p.read_text(encoding="utf-8")
    assert "aa-gone" not in json.dumps(edge_events(r))
    got = eh.edges_as_of(events(r), "2026-12-31")  # swept items are no edges any more
    assert not any("aa-gone" in t or "[forgotten]" in t for t in got)
    before = len(items(r))
    tick(r, D2)  # the page's edges are gone and the swept ones are no live edge: nothing logged
    assert items(r)[before:] == [] and "aa-gone" not in json.dumps(edge_events(r))


def test_undo_night_leaves_edge_events_alone(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-two"])
    tick(r, D1)
    v = Vault(r)
    day = edge_events(r)[0]["day"]
    assert undo.night_events(EventLog(v).iter_events(), day) == []  # not an action to undo
    assert not undo.undo_night(v, day, now=D2)
    ev0 = edge_events(r)[0]
    assert undo.undo_event(v, ev0["id"], now=D2) == {}  # a direct Undo does nothing, no void
    assert not [e for e in events(r) if e["kind"] == "void"]


def test_tonight_and_receipts_do_not_show_edge_events(root_plain):
    from keepfold import receipts, tonight

    r = root_plain
    page(r, "aa-one", related=["aa-two"])
    tick(r, D1)
    evs = list(EventLog(Vault(r)).iter_events())
    day = edge_events(r)[0]["day"]
    last = datetime.fromisoformat(day).replace(tzinfo=UTC) + timedelta(days=1, hours=12)
    row = tonight.night(Vault(r), evs, last, UTC)
    assert row["day"] == day and row["events"] == []
    assert not any(receipts.writes(e) for e in edge_events(r))
    assert all(tonight._what(e) is None for e in edge_events(r))


def test_no_change_tick_leaves_the_log_and_index_alone(root_plain):
    r = root_plain
    page(r, "aa-one", related=["aa-two"])
    tick(r, D1)
    before = [
        record.text_hash(p.read_text(encoding="utf-8"))
        for p in sorted((r / "events").rglob("*.jsonl"))
    ]
    tick(r, D2)
    after = [
        record.text_hash(p.read_text(encoding="utf-8"))
        for p in sorted((r / "events").rglob("*.jsonl"))
    ]
    assert before == after
