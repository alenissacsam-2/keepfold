"""kb/queue.py: the steward queue, on the real Store, View, filter and spaces (kit.py)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import kit
import pytest
from keepfold_business import audit, policy, queue, spaces
from keepfold_business import root as rootmod

from keepfold import receipts, seams
from keepfold.events import EventLog
from keepfold.vault import Vault

TEXT = "zebraquartz proposal text"
ADD = {"kind": "note", "title": TEXT, "fields": {"summary": "one line"}}


class World:
    def __init__(self, root):
        rootmod.set_setting(root, "team_id", "t-test")
        self.root, self.st = root, kit.store(root)
        self.a = kit.user(self.st, "ann")  # steward of ops
        self.b = kit.user(self.st, "bob")  # writer
        self.c = kit.user(self.st, "cleo")  # writer
        self.r = kit.user(self.st, "rae")  # reader
        spaces.create(root, self.st, "ops", "Ops", by=self.a)
        spaces.create(root, self.st, "hr", "HR", by=self.a)
        for sid in ("ops", "hr"):
            self.st.grants_add(sid, self.a, "steward" if sid == "ops" else "write", self.a)
        self.st.grants_add("ops", self.b, "write", self.a)
        self.st.grants_add("ops", self.c, "write", self.a)
        self.st.grants_add("ops", self.r, "read", self.a)
        self.st.grants_add("hr", self.a, "write", self.a)
        self.ops = root.resolve() / "spaces" / "ops"

    def view(self, uid):
        return policy.view_for(self.root, kit.principal(uid))

    def propose(self, uid=None, sid="ops", tool="keepfold_add", args=None, client="gate"):
        v = self.view(uid or self.b)
        with seams.acting_as(policy.Caller(kit.principal(v.user_id), v)):
            return queue.propose(self.root, v, sid, tool, args or dict(ADD), client)

    def vault(self):
        return Vault(self.ops)


@pytest.fixture
def w(team_root):
    return World(team_root)


def read_events(w):
    from keepfold_business import access

    with seams.acting_as(access.SYSTEM):
        return list(EventLog(w.vault()).iter_events())


def tree_text(path):
    # -shm is SQLite's shared-memory index: Windows locks it while a connection is open
    return "\n".join(
        p.read_bytes().decode("utf-8", "replace")
        for p in sorted(path.rglob("*"))
        if p.is_file() and not p.name.endswith("-shm")
    )


def refused(fn) -> bool:
    try:
        fn()
    except policy.Denied:
        return True
    return False


# ---- propose, pending, mine ------------------------------------------------------------------


def test_a_proposal_waits_in_the_space_and_only_its_steward_and_author_see_it(w):
    got = w.propose()
    assert got["status"] == "queued" and got["looks_like"] == []
    qid = got["id"]
    f = w.ops / ".keepfold" / "queue" / f"{qid}.json"
    rec = json.loads(f.read_text("utf-8"))
    assert rec["by"] == w.b and rec["client"] == f"{w.b}/gate" and rec["args"]["title"] == TEXT
    rows = queue.pending(w.root, w.view(w.a), "ops")
    assert [r["id"] for r in rows] == [qid] and rows[0]["args"]["title"] == TEXT
    assert [r["id"] for r in queue.mine(w.root, w.view(w.b))] == [qid]
    assert queue.mine(w.root, w.view(w.c)) == []  # another writer sees nothing of it
    for uid in (w.b, w.c, w.r):  # no steward grant in the space: no queue
        assert refused(lambda uid=uid: queue.pending(w.root, w.view(uid), "ops"))
    assert refused(lambda: queue.pending(w.root, w.view(w.a), "hr"))  # write there, not steward


def test_the_queued_event_holds_no_text_and_nothing_is_indexed(w):
    w.propose()
    queued = [
        e for e in read_events(w) if e["kind"] == "log" and e["payload"].get("kind") == "queued"
    ]
    assert len(queued) == 1 and "zebraquartz" not in json.dumps(queued)
    assert queued[0]["grader"]["client"] == f"{w.b}/gate"  # the server's stamp
    assert not receipts.writes(queued[0])  # bookkeeping, on no receipt
    v = w.view(w.a)
    with seams.acting_as(policy.Caller(kit.principal(w.a), v)):
        idx, lock = spaces.Indexes(w.root).get(v, "ops")
        with lock:
            assert idx.find("zebraquartz", None, 10) == []


def test_propose_refuses_without_write_and_gives_one_answer_for_a_missing_space(w):
    for uid, sid in ((w.r, "ops"), (w.b, "hr"), (w.b, "nospace"), (w.b, "../users")):
        with pytest.raises(policy.Denied) as e:
            w.propose(uid, sid)
        assert str(e.value) == "policy"
    assert queue.mine(w.root, w.view(w.b)) == []


@pytest.mark.parametrize(
    "tool,args,code",
    [
        ("keepfold_log", dict(ADD), "invalid_argument"),
        ("keepfold_add", {**ADD, "kind": "concept"}, "invalid_argument"),
        ("keepfold_add", {**ADD, "parent": "x"}, "invalid_argument"),
        ("keepfold_add", {**ADD, "title": "x" * 201}, "invalid_argument"),
        ("keepfold_add", {**ADD, "title": "key sk-" + "a1" * 20}, "secret_detected"),
        ("keepfold_add", {**ADD, "fields": {"summary": "ghp_" + "a" * 30}}, "secret_detected"),
        ("keepfold_add", {**ADD, "raw_text": "y" * 25_000}, "invalid_argument"),
        (
            "keepfold_patch",
            {"id": "x", "op": "revise", "target": "t", "text": "x"},
            "invalid_argument",
        ),
    ],
)
def test_propose_refuses_what_a_shared_space_does_not_take(w, tool, args, code):
    out = w.propose(tool=tool, args=args)
    assert out["error"] == code
    assert not list((w.ops / ".keepfold").glob("queue/*.json"))


def test_a_proposer_has_a_cap(w, monkeypatch):
    monkeypatch.setattr(queue, "PER_PROPOSER", 2)
    for i in range(2):
        assert "id" in w.propose(args={**ADD, "title": f"Idea number {i}"})
    assert w.propose(args={**ADD, "title": "Idea three"})["error"] == "invalid_argument"
    assert "id" in w.propose(w.c, args={**ADD, "title": "Cleo idea"})  # another's own cap


def test_a_new_title_that_looks_like_a_page_says_which(w):
    from keepfold_business import access

    with seams.acting_as(access.SYSTEM):
        w.vault().create_note("note", "merger-plan", {"title": "Merger plan"}, "# Merger plan\n")
    got = w.propose(args={**ADD, "title": "Merger plan"})
    assert got["looks_like"] == ["merger-plan"]


# ---- approve ---------------------------------------------------------------------------------


def test_an_approved_write_is_attributed_to_the_proposer_and_undoes(w):
    qid = w.propose()["id"]
    v = w.view(w.a)
    out = queue.approve(w.root, v, "ops", qid)
    assert out["ok"] is True and out["events"]
    page = kit.page_path(w.ops, "note", out["result"]["id"])
    assert TEXT in page.read_text("utf-8")
    assert not (w.ops / ".keepfold" / "queue" / f"{qid}.json").exists()
    assert queue.pending(w.root, v, "ops") == [] and queue.mine(w.root, w.view(w.b)) == []
    from keepfold_business import access

    with seams.acting_as(access.SYSTEM):
        rc = receipts.fold(w.vault(), datetime.now(UTC) - timedelta(hours=1))
    assert [r["client"] for r in rc] == [f"{w.b}/gate"]  # not the steward, not "Keepfold app"
    written = kit.page_path(w.ops, "note", out["result"]["id"]).relative_to(w.ops.resolve())
    assert rc[0]["pages"] == [written.as_posix()] and not rc[0]["undone"]
    done = [
        e["payload"]
        for e in read_events(w)
        if e["kind"] == "log" and e["payload"].get("kind") == "queue_done"
    ]
    assert done[0]["ref"] == qid and done[0]["result"] == "approved" and done[0]["by"] == w.a
    assert "zebraquartz" not in json.dumps(done)
    undone = queue.undo_approval(w.root, v, "ops", qid)
    assert undone["ok"] and undone["undone"] >= 1 and not page.exists()
    with seams.acting_as(access.SYSTEM):
        rc = receipts.fold(w.vault(), datetime.now(UTC) - timedelta(hours=1))
    assert rc[0]["undone"] is True


def test_the_steward_may_edit_before_approving(w):
    qid = w.propose()["id"]
    out = queue.approve(w.root, w.view(w.a), "ops", qid, edits={"title": "Edited title"})
    assert out["ok"] and out["result"]["id"] == "edited-title"
    assert not (kit.page_path(w.ops, "note", "zebraquartz-proposal-text")).exists()
    qid = w.propose(args={**ADD, "title": "Second"})["id"]
    for bad in ({"kind": "concept"}, {"title": "k sk-" + "a1" * 20}, {"nope": 1}):
        assert "error" in queue.approve(w.root, w.view(w.a), "ops", qid, edits=bad)
    assert (w.ops / ".keepfold" / "queue" / f"{qid}.json").exists()


def test_approve_is_for_the_stewards_of_that_space_and_that_space_only(w):
    qid = w.propose()["id"]
    f = w.ops / ".keepfold" / "queue" / f"{qid}.json"
    for uid, sid in ((w.b, "ops"), (w.r, "ops"), (w.a, "hr"), (w.a, "nospace")):
        assert refused(lambda uid=uid, sid=sid: queue.approve(w.root, w.view(uid), sid, qid))
        assert refused(lambda uid=uid, sid=sid: queue.reject(w.root, w.view(uid), sid, qid))
    assert f.exists()  # nothing happened
    w.st.grants_add("hr", w.a, "steward", w.a)  # steward of hr too: the id is not in hr's queue
    assert queue.approve(w.root, w.view(w.a), "hr", qid) == queue.NOT_FOUND
    assert f.exists()
    for bad in ("../x", "..\\x", qid + "0", "", None, 7, f"../../queue/{qid}"):
        assert queue.approve(w.root, w.view(w.a), "ops", bad) == queue.NOT_FOUND


def test_a_call_the_core_refuses_stays_queued_and_can_be_fixed(w):
    first, second = w.propose()["id"], w.propose()["id"]
    a = w.view(w.a)
    assert queue.approve(w.root, a, "ops", first)["ok"]
    out = queue.approve(w.root, a, "ops", second)  # the same title: keepfold_add's duplicate rule
    assert out["error"] == "duplicate_suggested"
    assert [r["id"] for r in queue.pending(w.root, a, "ops")] == [second]
    assert queue.approve(w.root, a, "ops", second, edits={"title": "A different title"})["ok"]


def test_a_queued_patch_runs_on_the_page_when_approved(w):
    from keepfold_business import access

    with seams.acting_as(access.SYSTEM):
        w.vault().create_note("note", "plan", {"title": "Plan"}, "# Plan\n\n## Notes\n")
    args = {"id": "plan", "op": "append_to_section", "target": "Notes", "text": "added line"}
    got = w.propose(tool="keepfold_patch", args=args)
    assert (kit.page_path(w.ops, "note", "plan")).read_text("utf-8").count("added line") == 0
    assert queue.approve(w.root, w.view(w.a), "ops", got["id"])["ok"]
    assert "added line" in (kit.page_path(w.ops, "note", "plan")).read_text("utf-8")


def test_the_queue_closes_when_the_license_has_expired(w, monkeypatch):
    qid = w.propose()["id"]
    monkeypatch.setattr(policy, "_shared_allowed", lambda root: False)
    v = w.view(w.a)
    assert not v.steward
    assert refused(lambda: queue.pending(w.root, v, "ops"))
    assert refused(lambda: queue.approve(w.root, v, "ops", qid))
    assert refused(lambda: w.propose())


# ---- reject ----------------------------------------------------------------------------------


def test_a_rejected_proposal_is_gone_not_hidden(w):
    qid = w.propose(
        args={
            **ADD,
            "title": "Rejectable quartzkiwi text",
            "fields": {"summary": "quartzkiwi again"},
        }
    )["id"]
    assert "quartzkiwi" in tree_text(w.ops)
    assert queue.reject(w.root, w.view(w.a), "ops", qid) == {
        "ok": True,
        "id": qid,
        "status": "rejected",
    }
    assert "quartzkiwi" not in tree_text(w.ops)  # not in the space folder at all
    assert "quartzkiwi" not in tree_text(w.root / "server")
    assert queue.pending(w.root, w.view(w.a), "ops") == []
    assert queue.reject(w.root, w.view(w.a), "ops", qid) == queue.NOT_FOUND
    assert queue.approve(w.root, w.view(w.a), "ops", qid) == queue.NOT_FOUND
    assert [
        e["payload"]["result"]
        for e in read_events(w)
        if e["kind"] == "log" and e["payload"].get("kind") == "queue_done"
    ] == ["rejected"]


def test_each_step_writes_one_audit_record_without_text(w):
    q1, q2 = w.propose()["id"], w.propose(args={**ADD, "title": "Other idea"})["id"]
    queue.approve(w.root, w.view(w.a), "ops", q1)
    queue.reject(w.root, w.view(w.a), "ops", q2)
    audit.flush(w.root)
    rows = audit.rows(w.root, {}, 0, 100)
    assert sorted(r["action"] for r in rows) == [
        "queue.approve",
        "queue.propose",
        "queue.propose",
        "queue.reject",
    ]
    assert "zebraquartz" not in json.dumps(rows) and audit.verify(w.root)["ok"]


def test_a_queued_patch_ignores_the_sdk_filled_dialog_answer(w):
    # the MCP SDK fills keepfold_patch's `click` with Keepfold's own dialog answer; it is no
    # caller argument, so a steward's own patch of a shared page still queues
    class Answer:
        action = "accept"

    args = {
        "id": "plan",
        "op": "append_to_section",
        "target": "Notes",
        "text": "x",
        "click": Answer(),
    }
    assert "id" in w.propose(tool="keepfold_patch", args=args)
