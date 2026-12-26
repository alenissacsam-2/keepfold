"""Contradictions between proposals in a shared space are flagged for the steward, and what a
steward decides about them is recorded (kb/queue.py conflicts and decisions, kb/cascade.py)."""

from __future__ import annotations

import json

import kit
import pytest
from keepfold_business import access, cascade, policy, queue, web_member
from test_queue import World, read_events, tree_text

from keepfold import seams

PAGE = "merger-plan"
BASE = "The team uses Postgres for storage"
NO = "The team never uses Postgres for storage"
PATCH = {"id": PAGE, "op": "append_to_section", "target": "Notes"}


def patch(text):
    return {**PATCH, "text": text}


@pytest.fixture
def w(team_root):
    world = World(team_root)
    with seams.acting_as(access.SYSTEM):
        world.vault().create_note(
            "note", PAGE, {"title": "Merger plan"}, f"# Merger plan\n\n## Notes\n- {BASE}\n"
        )
    return world


def rows(w):
    return {r["id"]: r for r in queue.pending(w.root, w.view(w.a), "ops")}


def decisions(w):
    with seams.acting_as(access.SYSTEM):
        return queue.decisions(w.vault())


def stored(w, qid):
    return json.loads((w.ops / ".keepfold" / "queue" / f"{qid}.json").read_text("utf-8"))


def two_opposed(
    w,
    first="Team lead says: we are moving off the default stack for storage",
    second="Team lead says: we are not moving off the default stack for storage",
):
    a = w.propose(w.b, tool="keepfold_patch", args=patch(first))["id"]
    b = w.propose(w.c, tool="keepfold_patch", args=patch(second))["id"]
    return a, b


def test_two_opposite_proposals_on_one_page_flag_each_other(w):
    a, b = two_opposed(w)
    got = rows(w)
    assert [c["with"] for c in got[a]["conflicts"]] == [b]
    assert [c["with"] for c in got[b]["conflicts"]] == [a]
    assert got[a]["conflicts"][0]["line"].endswith("not moving off the default stack for storage")
    assert stored(w, a)["conflicts"] == [{"with": b}]  # refs on disk, never the other's text
    assert "not moving" not in json.dumps(stored(w, a))


def test_a_proposal_opposing_the_page_is_flagged_and_a_neighbour_is_not(w):
    bad = w.propose(w.b, tool="keepfold_patch", args=patch(f"- {NO}"))["id"]
    fine = w.propose(w.c, tool="keepfold_patch", args=patch("- Backups run nightly"))["id"]
    got = rows(w)
    assert got[bad]["conflicts"] == [{"with": "page", "page": PAGE, "yours": NO, "line": BASE}]
    assert got[fine]["conflicts"] == []
    assert "conflicts" not in stored(w, fine)
    copy = w.propose(w.c, tool="keepfold_patch", args=patch(f"- {BASE}"))["id"]  # same facts
    assert rows(w)[copy]["conflicts"] == [{"with": bad, "yours": BASE, "line": NO}]  # not "page"


def test_proposals_on_other_pages_or_other_ops_do_not_clash(w):
    with seams.acting_as(access.SYSTEM):
        w.vault().create_note("note", "other", {"title": "Other"}, "# Other\n\n## Notes\n- x\n")
    a = w.propose(w.b, tool="keepfold_patch", args=patch(f"- {NO} "))["id"]
    b = w.propose(w.c, tool="keepfold_patch", args={**patch(f"- {BASE}"), "id": "other"})["id"]
    tick = w.propose(
        w.c,
        tool="keepfold_patch",
        args={"id": PAGE, "op": "set_field", "target": "summary", "text": NO},
    )["id"]
    assert [c["with"] for c in rows(w)[a]["conflicts"]] == ["page"]  # not b, not the field
    assert rows(w)[b]["conflicts"] == [] and rows(w)[tick]["conflicts"] == []


def test_new_pages_with_opposite_titles_flag_each_other(w):
    a = w.propose(w.b, args={"kind": "decision", "title": "We always ship on Fridays"})["id"]
    b = w.propose(w.c, args={"kind": "decision", "title": "We never ship on Fridays"})["id"]
    got = rows(w)
    assert [c["with"] for c in got[a]["conflicts"]] == [b]
    assert [c["with"] for c in got[b]["conflicts"]] == [a]


def test_approving_a_conflict_records_one_decision_with_stamped_fields(w):
    a, b = two_opposed(w)
    out = queue.approve(w.root, w.view(w.a), "ops", a, reason="Lead confirmed the move")
    assert out["ok"]
    (d,) = decisions(w)
    assert d["ref"] == a and d["outcome"] == "approved" and d["by"] == w.a
    assert d["page"] == PAGE and d["others"] == [b] and d["reason"] == "Lead confirmed the move"
    ev = next(e for e in read_events(w) if e["id"] == d["id"])
    assert ev["kind"] == "log" and ev["source"] == "self" and ev["ts"] and ev["day"]
    assert ev["grader"]["client"] == w.a  # stamped by the server, not taken from the call
    page = (kit.page_path(w.ops, "note", PAGE)).read_text("utf-8")
    assert "Decisions" not in page and "Lead confirmed" not in page  # the page is not touched
    assert "not moving" not in page and "not moving" not in json.dumps(d)
    assert rows(w)[b]["conflicts"][0]["with"] == "page"  # b now clashes with the page's new line
    assert "conflicts" not in queue.mine(w.root, w.view(w.c))[0]


def test_an_approval_without_a_conflict_records_no_decision(w):
    q = w.propose(w.b, tool="keepfold_patch", args=patch("- Backups run nightly"))["id"]
    assert queue.approve(w.root, w.view(w.a), "ops", q)["ok"]
    assert decisions(w) == []
    assert "## Decisions" not in (kit.page_path(w.ops, "note", PAGE)).read_text("utf-8")


def test_a_rejected_loser_is_only_its_queue_id_in_the_record(w):
    a, b = two_opposed(
        w,
        second="Zebracanary says we are not moving off the stack for storage",
        first="Zebracanary says we are moving off the stack for storage",
    )
    out = queue.reject(w.root, w.view(w.a), "ops", b, reason="Superseded by the lead's call")
    assert out["ok"]
    (d,) = decisions(w)
    assert d["ref"] == b and d["outcome"] == "rejected" and d["others"] == [a]
    assert d["reason"] == "Superseded by the lead's call"
    assert "not moving off" not in tree_text(w.ops)  # the rejected text is gone everywhere
    assert list(rows(w)[a]["conflicts"]) == []  # b closed: a no longer clashes with it
    assert "conflicts" not in stored(w, a)


def test_a_loser_rejected_after_the_win_adds_a_record_only_with_a_reason(w):
    a, b = two_opposed(w)
    queue.approve(w.root, w.view(w.a), "ops", a)
    queue.reject(w.root, w.view(w.a), "ops", b)  # already named as the loser: no second record
    assert [d["outcome"] for d in decisions(w)] == ["approved"]
    c = w.propose(w.c, tool="keepfold_patch", args=patch(f"- {NO}"))["id"]
    queue.reject(w.root, w.view(w.a), "ops", c, reason="Not what we decided")
    assert [d["outcome"] for d in decisions(w)] == ["approved", "rejected"]


def test_a_reason_is_one_short_line_without_secrets(w):
    a, _ = two_opposed(w)
    for bad in ("x" * 301, 5, "key sk-" + "a1" * 20):
        assert "error" in queue.approve(w.root, w.view(w.a), "ops", a, reason=bad)
        assert "error" in queue.reject(w.root, w.view(w.a), "ops", a, reason=bad)
    assert (w.ops / ".keepfold" / "queue" / f"{a}.json").exists() and decisions(w) == []


def test_only_the_steward_reads_conflicts(w):
    a, b = two_opposed(w)
    mine = queue.mine(w.root, w.view(w.b))
    assert [r["id"] for r in mine] == [a] and "conflicts" not in mine[0]
    assert "conflicts" not in web_member._item(w.st, mine[0])
    assert "conflicts" in web_member._item(w.st, rows(w)[a])
    for uid in (w.b, w.c, w.r):
        with pytest.raises(policy.Denied):
            queue.pending(w.root, w.view(uid), "ops")


def test_team_forget_drops_the_decisions_of_the_page(w):
    a, b = two_opposed(w)
    queue.approve(w.root, w.view(w.a), "ops", a, reason="canaryreason4x")
    assert "canaryreason4x" in tree_text(w.ops)
    got = cascade.forget(w.root, w.view(w.a), ["ops"], PAGE)
    assert "error" not in got
    assert all(d.get("forgotten") or "reason" not in d for d in decisions(w))
    assert "canaryreason4x" not in tree_text(w.ops)


def test_removing_a_user_clears_the_refs_to_their_proposals(w):
    a, b = two_opposed(w)
    assert stored(w, b)["conflicts"] == [{"with": a}]
    w.st.users_set(w.b, status="disabled")
    out = cascade.remove_user(w.root, w.st, w.b, w.a, export=False)
    assert out["proposals"] == 1
    assert "conflicts" not in stored(w, b) and rows(w)[b]["conflicts"] == []


def test_a_conflicting_add_approval_still_undoes_and_keeps_its_decision(w):
    a = w.propose(w.b, args={"kind": "decision", "title": "We always ship on Fridays"})["id"]
    b = w.propose(w.c, args={"kind": "decision", "title": "We never ship on Fridays"})["id"]
    out = queue.approve(w.root, w.view(w.a), "ops", a, reason="Release lead's call")
    page = kit.page_path(w.ops, "decision", out["result"]["id"])
    assert page.exists() and "Decisions" not in page.read_text("utf-8")
    got = queue.undo_approval(w.root, w.view(w.a), "ops", a)
    assert got["undone"] >= 1 and got["kept"] == 0 and not page.exists()
    assert [(d["ref"], d["others"]) for d in decisions(w)] == [(a, [b])]


def test_undoing_a_conflicting_patch_does_what_undoing_a_plain_one_does(w):
    plain = w.propose(w.b, tool="keepfold_patch", args=patch("- Backups run nightly"))["id"]
    queue.approve(w.root, w.view(w.a), "ops", plain)
    want = queue.undo_approval(w.root, w.view(w.a), "ops", plain)
    a, b = two_opposed(w)
    queue.approve(w.root, w.view(w.a), "ops", a, reason="ok")
    page = (kit.page_path(w.ops, "note", PAGE)).read_text("utf-8")
    assert queue.undo_approval(w.root, w.view(w.a), "ops", a) == want  # the core's own rule
    assert (kit.page_path(w.ops, "note", PAGE)).read_text(
        "utf-8"
    ) == page  # the decision wrote none
    assert [d["ref"] for d in decisions(w)] == [a]


def test_closing_keeps_the_refs_level_without_a_full_pass(w):
    a, b = two_opposed(w)
    c = w.propose(w.c, tool="keepfold_patch", args=patch("- Backups run nightly"))["id"]
    queue.approve(w.root, w.view(w.a), "ops", a)
    assert stored(w, b)["conflicts"] == [{"with": "page"}]  # a is gone; its line now clashes
    assert "conflicts" not in stored(w, c)
    queue.reject(w.root, w.view(w.a), "ops", b)
    assert "conflicts" not in stored(w, c)


def test_a_propose_costs_about_the_same_with_200_open_appends(w, monkeypatch):
    import time

    monkeypatch.setattr(queue, "PER_PROPOSER", 10_000)
    parsed = []
    real_loads = queue.json.loads

    def count_records(*a, **k):
        # only a proposal record counts: the event clock also parses the tail of the newest
        # event file on every append (bounded to its last 64 KB, eventclock.newest_ts), which is
        # not the queue and grows until the log passes that size
        got = real_loads(*a, **k)
        if isinstance(got, dict) and {"tool", "args", "by"} <= got.keys():
            parsed.append(1)
        return got

    monkeypatch.setattr(queue.json, "loads", count_records)
    reads = []  # record parses per propose
    for i in range(200):
        parsed.clear()
        got = w.propose(
            w.b,
            tool="keepfold_patch",
            args=patch(
                f"- Item {i}: the service {'never ' if i % 2 else ''}uses cache tier {i % 7} lane "
                f"{i}"
            ),
        )
        reads.append(len(parsed))
        assert got.get("id"), got
    # a clock ratio of two proposes is no test: the queue stats every open record (linear by
    # design) while a propose is mostly fsync, so the ratio moves with the disk (4.1 ms to 17.1 ms
    # on a macOS runner). What must not grow is the parsing: a record is read once, not per propose.
    assert max(reads[-10:]) <= max(reads[:10]), reads
    with seams.acting_as(access.SYSTEM):
        rows_, vault = queue._rows("ops", w.vault()), w.vault()
        t = time.perf_counter()
        queue.conflicts_for(vault, rows_[-1], rows_)
        assert time.perf_counter() - t < 0.03
