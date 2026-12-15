"""R80: the admin usage API. Counts per user, space and day come from one pass over the audit log;
nothing in the body is page text, a path, an IP or audit meta."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta

import pytest
from gate_kit import build_world, sign_in_both
from keepfold_business import audit
from webkit import call

U = "/api/team/admin/usage"
IP = "203.0.113.77"


@pytest.fixture
def w(team_root, team_cfg, https_app):
    return sign_in_both(build_world(team_root, team_cfg, https_app))


def ts(days_ago: int, hour: int = 10) -> str:
    d = datetime.now(UTC).replace(hour=hour, minute=0, second=0, microsecond=0)
    return (d - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def seed(root, recs):
    """Audit records with chosen timestamps: (days_ago, action, actor, space, result, hour)."""
    rows = [
        {
            "ts": ts(d, h),
            "action": a,
            "actor": who,
            "via": "web",
            "space": sp,
            "ids": [],
            "result": res,
            "meta": {"ip": IP},
        }
        for d, a, who, sp, res, h in recs
    ]
    with audit._filelock(root):
        audit._append(root, sorted(rows, key=lambda r: r["ts"]))


def body(w, path=U):
    r = call(w, "admin", "GET", path)
    assert r.status_code == 200
    return r


def test_only_an_admin_may_ask(w):
    assert call(w, None, "GET", U).status_code == 401
    assert call(w, "a", "GET", U).status_code == 403
    assert call(w, "b", "GET", U).status_code == 403


def test_counts_per_user_space_and_day_match_the_log(w):
    a, b = w.ids["a"], w.ids["b"]
    seed(
        w.root,
        [
            (0, "mcp.read", a, "hr", "ok", 9),
            (0, "web.read", a, "hr", "ok", 9),
            (0, "mcp.read", b, None, "ok", 9),
            (0, "mcp.read", b, None, "denied", 9),
            (0, "mcp.write", a, "hr", "ok", 11),
            (1, "mcp.write", a, "hr", "ok", 11),
            (1, "queue.propose", b, "hr", "ok", 12),
            (1, "queue.approve", a, "hr", "ok", 12),
            (2, "auth.signin", b, None, "ok", 8),
            (40, "mcp.write", a, "hr", "ok", 8),  # outside a 30-day window
        ],
    )
    j = body(w).json()
    users = {u["id"]: u for u in j["users"]}
    ua, ub = users[a], users[b]
    assert (ua["reads"], ua["writes"], ua["proposals"], ua["approvals"]) == (2, 2, 0, 1)
    assert (ub["reads"], ub["writes"], ub["proposals"], ub["approvals"]) == (1, 0, 1, 0)
    assert ub["last_signin"] == ts(2, 8) and ua["last_signin"] is None
    assert ua["last_active"] >= ts(0, 11) and {u["role"] for u in j["users"]} == {"member", "admin"}
    hr = next(s for s in j["spaces"] if s["id"] == "hr")
    assert hr["writes"] == 2 and hr["members"] == 1 and hr["proposals_open"] == 0
    assert j["seats"]["mode"] and set(j["seats"]) == {"licensed", "used", "mode"}
    day = {d["day"]: d for d in j["daily"]}
    today = ts(0)[:10]
    assert day[today]["reads"] == 3 and day[today]["writes"] == 1
    assert day[today]["active_users"] >= 2 and day[ts(1)[:10]]["writes"] == 1


def test_a_run_of_reads_counts_every_record(w):
    a = w.ids["a"]
    for _ in range(25):  # buffered reads, as a busy session makes them
        audit.record(w.root, "mcp.read", actor=a, via="mcp", space="hr", ids=["p"])
    mine = next(u for u in body(w).json()["users"] if u["id"] == a)
    assert mine["reads"] == 25


def test_daily_has_one_row_per_day_with_zeros(w):
    seed(w.root, [(3, "mcp.read", w.ids["a"], "hr", "ok", 9)])
    j = body(w, U + "?days=7").json()
    assert len(j["daily"]) == 7
    days = [d["day"] for d in j["daily"]]
    assert days == sorted(days) and days[-1] == ts(0)[:10] and days[0] == ts(6)[:10]
    assert next(d for d in j["daily"] if d["day"] == ts(3)[:10])["reads"] == 1
    assert next(d for d in j["daily"] if d["day"] == ts(5)[:10]) == {
        "day": ts(5)[:10],
        "active_users": 0,
        "reads": 0,
        "writes": 0,
    }


def test_a_failed_sign_in_is_not_activity(w):
    b = w.ids["b"]
    seed(w.root, [(5, "auth.fail", b, None, "ok", 9), (5, "auth.lockout", b, None, "ok", 9)])
    j = body(w, U + "?days=7").json()
    assert next(d for d in j["daily"] if d["day"] == ts(5)[:10])["active_users"] == 0


def test_days_clamps_and_a_bad_value_falls_back(w):
    assert len(body(w, U + "?days=0").json()["daily"]) == 1
    assert len(body(w, U + "?days=9999").json()["daily"]) == 365
    assert len(body(w, U + "?days=abc").json()["daily"]) == 30
    assert len(body(w).json()["daily"]) == 30


def test_a_deleted_user_is_not_listed_and_no_ip_or_meta_leaks(w):
    seed(w.root, [(0, "mcp.read", w.ids["a"], "hr", "ok", 9)])
    w.store.users_delete(w.ids["b"])
    text = body(w).text
    assert w.ids["b"] not in text and w.ids["a"] in text
    assert IP not in text and "meta" not in text and "ip" not in json.loads(text)["users"][0]
    assert "Headcount" not in text and str(w.root) not in text


def test_it_writes_no_audit_record(w):
    body(w)
    before = len(audit.rows(w.root, None, 0, 100000))
    body(w)
    assert len(audit.rows(w.root, None, 0, 100000)) == before


@pytest.mark.perf
def test_20000_records_over_30_days_answer_in_1_5_s(w):
    if os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.skip("timing benchmark: run alone with -m perf")
    ids = [w.ids["a"], w.ids["b"], w.ids["admin"]]
    acts = ["mcp.read", "web.read", "mcp.read", "mcp.write", "queue.propose", "auth.signin"]
    seed(w.root, [(i % 30, acts[i % 6], ids[i % 3], "hr", "ok", i % 24) for i in range(20000)])
    t = time.perf_counter()
    assert call(w, "admin", "GET", U).status_code == 200
    took = time.perf_counter() - t
    print(f"usage over 20000 records: {took * 1000:.0f} ms")
    assert took < 1.5
