"""R79: `GET /api/team/home`. A member sees only what their View reads; a steward sees the queue;
only an admin gets health and the audit tail; one request builds no vault index."""

from __future__ import annotations

import os
import time

import pytest
from gate_kit import CANARIES, build_world, sign_in_both
from keepfold_business import audit, policy, queue, web_home
from test_usage import seed
from webkit import call

from keepfold import seams

H = "/api/team/home"
TITLE = "Onboarding checklist"


@pytest.fixture
def w(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


def propose(w, title=TITLE, who="a"):
    p = policy.Principal(w.ids[who], "mcp", None, "t")
    v = policy.view_for(w.root, p)
    with seams.acting_as(policy.Caller(p, v)):
        return queue.propose(
            w.root,
            v,
            "hr",
            "keepfold_add",
            {"kind": "note", "title": title, "fields": {"summary": "one line"}},
            "claude-ai",
        )["id"]


def approve(w, qid):
    r = call(w, "a", "POST", "/api/team/queue/approve", {"space": "hr", "id": qid})
    assert r.status_code == 200


def test_the_route_needs_a_session(w):
    assert call(w, None, "GET", H).status_code == 401


def test_a_member_sees_a_change_only_in_a_space_they_can_read(w):
    approve(w, propose(w))
    seen = call(w, "a", "GET", H).json()["changed"]
    assert len(seen) == 1
    row = seen[0]
    assert row["title"] == TITLE and row["space"] == "hr" and row["space_name"] == "HR"
    assert row["page"].startswith("@hr/") and row["by_name"] == "Alice" and row["when"]
    assert set(row) == {"space", "space_name", "page", "title", "when", "by_name"}
    other = call(w, "b", "GET", H)
    assert other.json()["changed"] == [] and TITLE not in other.text
    assert CANARIES["hr_title"] not in other.text and CANARIES["hr_body"] not in other.text


def test_a_steward_sees_the_queue_count_and_rows(w):
    q1, q2 = propose(w, "One"), propose(w, "Two")
    j = call(w, "a", "GET", H).json()
    assert j["review"]["count"] == 2 and j["review"]["mine_open"] == 2
    rows = {r["qid"]: r for r in j["review"]["rows"]}
    assert set(rows) == {q1, q2}
    assert rows[q1]["space"] == "hr" and rows[q1]["tool"] == "keepfold_add"
    assert rows[q1]["age_days"] == 0 and rows[q1]["proposer_name"] == "Alice"
    assert set(rows[q1]) == {"qid", "space", "tool", "age_days", "proposer_name"}


def test_a_plain_member_gets_mine_open_and_no_health_or_audit(w):
    propose(w)
    j = call(w, "b", "GET", H).json()
    assert j["review"] == {"count": 0, "rows": [], "mine_open": 0}
    assert "health" not in j and "audit" not in j
    ja = call(w, "a", "GET", H).json()
    assert "health" not in ja and "audit" not in ja


def test_an_admin_gets_health_equal_to_the_status_route_and_the_last_audit_records(w):
    j = call(w, "admin", "GET", H).json()
    status = call(w, "admin", "GET", "/api/team/admin/status").json()
    for d in (j["health"], status):
        d.pop("disk")  # free space moves between two calls
    assert j["health"] == status
    assert 0 < len(j["audit"]) <= 10
    assert all(set(r) == {"action", "actor_name", "ts", "result"} for r in j["audit"])
    assert "meta" not in call(w, "admin", "GET", H).text


def unnamed(w):
    """A steward of hr with no display name: their email must never be shown to anyone."""
    uid = w.store.users_add("nameless@firm.test", "", "member")
    w.ids["c"] = uid
    w.store.grants_add("hr", uid, "steward", by=w.ids["a"])
    return uid


def test_no_email_is_shown_and_a_gone_person_is_a_former_member(w):
    uid = unnamed(w)
    qid = propose(w, "By nameless", who="c")
    rows = call(w, "a", "GET", H).json()["review"]["rows"]
    assert [r["proposer_name"] for r in rows] == ["a member"]
    approve(w, qid)
    seen = call(w, "a", "GET", H)
    assert seen.json()["changed"][0]["by_name"] == "a member"
    assert (
        "nameless@firm.test" not in seen.text
        and "nameless@firm.test" not in call(w, "b", "GET", H).text
    )
    w.store.users_delete(uid)
    after = call(w, "a", "GET", H)
    assert after.json()["changed"][0]["by_name"] == "a former member"
    propose(w, "Second", who="a")
    queue_rows = call(w, "a", "GET", H).json()["review"]["rows"]
    assert [r["proposer_name"] for r in queue_rows] == ["Alice"]
    w.store.users_delete(w.ids["b"])
    seed(
        w.root,
        [
            (0, "mcp.read", w.ids["b"], "hr", "ok", 9),
            (0, "mcp.read", uid, "hr", "ok", 9),
            (0, "server.start", "system", None, "ok", 9),
        ],
    )
    adm = call(w, "admin", "GET", H)
    actors = [r["actor_name"] for r in adm.json()["audit"]]
    assert {"a former member", "system"} <= set(actors) and "nameless@firm.test" not in adm.text


def test_titles_are_read_for_the_newest_twenty_pages_only(w, monkeypatch):
    qids = [propose(w, f"Page {i}", who="a") for i in range(22)]
    for q in qids:
        approve(w, q)
    reads = []
    real = web_home.Vault.read
    monkeypatch.setattr(
        web_home.Vault, "read", lambda self, k, i: (reads.append(i), real(self, k, i))[1]
    )
    rows = call(w, "a", "GET", H).json()["changed"]
    assert len(rows) == 20 and len(reads) == 20
    assert rows == sorted(rows, key=lambda r: r["when"], reverse=True)


def test_admin_health_is_kept_for_60_seconds(w, monkeypatch):
    calls, now = [], [1000.0]
    real = web_home.web_admin.status
    monkeypatch.setattr(web_home.web_admin, "status", lambda *a: (calls.append(1), real(*a))[1])
    monkeypatch.setattr(web_home, "_clock", lambda: now[0])
    web_home._HEALTH.clear()
    first = call(w, "admin", "GET", H).json()["health"]
    now[0] += 59
    assert call(w, "admin", "GET", H).json()["health"] == first and len(calls) == 1
    now[0] += 2
    call(w, "admin", "GET", H)
    assert len(calls) == 2
    for n in (3, 4):  # the Status route is never kept: each call runs status
        assert call(w, "admin", "GET", "/api/team/admin/status").status_code == 200
        assert len(calls) == n


def test_days_clamps_and_a_bad_value_falls_back(w):
    approve(w, propose(w))
    for q in ("days=0", "days=9999", "days=abc", "days=1", ""):
        r = call(w, "a", "GET", H + ("?" + q if q else ""))
        assert r.status_code == 200 and len(r.json()["changed"]) == 1


def test_it_builds_no_index_and_writes_no_audit_record(w):
    approve(w, propose(w))
    idx = lambda: {p for p in w.root.rglob("index.db")}  # noqa: E731
    before_idx, before = idx(), len(audit.rows(w.root, None, 0, 100000))
    call(w, "a", "GET", H)
    call(w, "admin", "GET", H)
    assert idx() == before_idx and len(audit.rows(w.root, None, 0, 100000)) == before


@pytest.mark.perf
def test_home_answers_in_300_ms_with_2000_records_and_50_proposals(w):
    if os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.skip("timing benchmark: run alone with -m perf")
    w.store.grants_add("hr", w.ids["admin"], "steward", by=w.ids["a"])
    for i in range(50):
        propose(w, f"Proposal {i}", who=("a", "admin")[i % 2])  # 25 open per proposer
    seed(w.root, [(i % 7, "mcp.read", w.ids["a"], "hr", "ok", i % 24) for i in range(2000)])
    for who, limit in (("a", 0.3), ("admin", 0.8), ("admin", 0.3)):
        # the first admin call is cold: main's status() (chain verify + backup scan) dominates it
        t = time.perf_counter()
        assert call(w, who, "GET", H).status_code == 200
        took = time.perf_counter() - t
        print(f"home as {who} (limit {limit}): {took * 1000:.0f} ms")
        assert took < limit
