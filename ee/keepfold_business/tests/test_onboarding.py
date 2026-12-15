"""R30: `GET /api/team/who` and `GET /api/team/onboarding`, on a team with approved writes seeded
through the real queue (propose, approve), under a clock the tests move."""

from __future__ import annotations

import json
import os
import random
import time
from datetime import UTC, datetime, timedelta

import pytest
from gate_kit import build_world, plant, web_login
from keepfold_business import access, policy, queue, spaces
from webkit import call

from keepfold import seams
from keepfold.events import EventLog
from keepfold.index import MAX_HITS
from keepfold.vault import Vault

WORD = "zebraquartz"
SECRET = "Layoff roster"


class Clock:
    now = None


@pytest.fixture
def w(team_root, team_cfg, https_app, monkeypatch):
    """a: steward of hr and ops. b: reads ops. c, d: write ops. e: writes hr (only). The clock
    `Clock.now` (None: real time) stamps the events the queue writes."""
    orig = EventLog.append

    def stamped(self, **kw):
        return orig(self, **{**kw, **({"now": Clock.now} if Clock.now else {})})

    monkeypatch.setattr(EventLog, "append", stamped)
    Clock.now = None
    w = build_world(team_root, team_cfg, https_app)
    st = w.store
    w.ids["e"] = w.ids["admin"]  # Root: the evaluation allows 5 active users
    for who, name in (("c", "Cleo"), ("d", "Dora")):
        w.ids[who] = st.users_add(f"{who}@firm.test", name, "member")
    spaces.create(team_root, st, "ops", "Ops", by=w.ids["a"])
    for who, perm in (("a", "steward"), ("b", "read"), ("c", "write"), ("d", "write")):
        st.grants_add("ops", w.ids[who], perm, by=w.ids["a"])
    st.grants_add("hr", w.ids["e"], "write", by=w.ids["a"])
    for who in ("b", "c", "a"):
        web_login(w, who)
    return w


def view(w, who):
    return policy.view_for(w.root, policy.Principal(w.ids[who], "mcp", None, "t"))


def make(w, sid, pid, title, kind="note"):
    with seams.acting_as(access.SYSTEM):
        Vault(spaces.space_root(w.root, sid)).create_note(
            kind,
            pid,
            {"title": title, **({"status": "accepted"} if kind == "decision" else {})},
            f"# {title}\n\n## Notes\n",
        )


def write(w, sid, pid, text, who, days_ago=0):
    """`who` proposes a line on page `pid`; steward `a` approves it, `days_ago` days back."""
    Clock.now = datetime.now(UTC) - timedelta(days=days_ago) if days_ago else None
    v = view(w, who)
    with seams.acting_as(policy.Caller(policy.Principal(w.ids[who], "mcp", None, "t"), v)):
        q = queue.propose(
            w.root,
            v,
            sid,
            "keepfold_patch",
            {"id": pid, "op": "append_to_section", "target": "Notes", "text": text},
            "app",
        )["id"]
    va = view(w, "a")
    with seams.acting_as(policy.Caller(policy.Principal(w.ids["a"], "mcp", None, "t"), va)):
        assert queue.approve(w.root, va, sid, q)["ok"]
    Clock.now = None


def seed_who(w):
    make(w, "ops", "plan", "Ops plan")
    make(w, "ops", "plan2", "Ops plan two")
    make(w, "hr", "secret", f"{SECRET} {WORD}")
    for i in range(3):
        write(w, "ops", "plan", f"{WORD} cleo line {i}", "c")
    write(w, "ops", "plan2", f"{WORD} dora line", "d")
    for i in range(2):
        write(w, "hr", "secret", f"{WORD} root line {i}", "e")
    spaces.refresh(w.root)


def who(w, asker, q=WORD):
    r = call(w, asker, "GET", f"/api/team/who?q={q}")
    assert r.status_code == 200, r.text
    return r


def test_who_ranks_members_by_approved_lines(w):
    seed_who(w)
    body = who(w, "b").json()
    assert [(p["name"], p["lines"], p["approved"]) for p in body["people"]] == [
        ("Alice", 0, 4),
        ("Cleo", 3, 0),
        ("Dora", 1, 0),
    ]
    cleo = body["people"][1]
    assert cleo["pages"] == ["@ops/plan"] and cleo["last_day"]
    assert {h["id"] for h in body["pages"]} == {"@ops/plan", "@ops/plan2"}
    assert "@" not in json.dumps([p["name"] for p in body["people"]])  # names, never an email
    assert not any(i in who(w, "b").text for i in w.ids.values())  # never a user id


def test_an_unreadable_space_never_shows_in_who(w):
    seed_who(w)
    text = who(w, "b").text
    for leak in ("Root", SECRET, "@hr/", "secret", "hr root"):
        assert leak not in text
    assert '"approved": 4' in json.dumps(who(w, "b").json()["people"][0]).replace(
        '"approved":4', '"approved": 4'
    )
    # the control: the steward of both spaces sees Root, the title and the hr ref
    full = who(w, "a").text
    assert "Root" in full and "@hr/secret" in full and SECRET in full


def test_a_deleted_user_is_left_out_of_who(w):
    seed_who(w)
    assert w.store.users_delete(w.ids["d"])
    names = [p["name"] for p in who(w, "b").json()["people"]]
    assert names == ["Alice", "Cleo"]
    assert "Dora" not in who(w, "b").text and "former" not in who(w, "b").text


def test_who_with_a_blank_or_missing_query(w):
    seed_who(w)
    for q in ("", "%20%20"):
        assert who(w, "b", q).json() == {"people": [], "pages": []}
    assert call(w, "b", "GET", "/api/team/who").json() == {"people": [], "pages": []}
    assert call(w, None, "GET", f"/api/team/who?q={WORD}").status_code == 401


def test_who_writes_one_audit_note_and_no_vault_file(w):
    seed_who(w)
    from keepfold_business import audit

    n = len(audit.rows(w.root, {}, 0, 10**6))
    before = sorted(
        p
        for p in w.root.rglob("*")
        if p.is_file() and "audit" not in p.parts and "server" not in p.parts and p.suffix == ".md"
    )
    who(w, "b")
    rows = audit.rows(w.root, {}, 0, 10**6)
    assert len(rows) == n + 1 and rows[0]["action"] == "web.read"
    assert before == sorted(
        p
        for p in w.root.rglob("*")
        if p.is_file() and "audit" not in p.parts and "server" not in p.parts and p.suffix == ".md"
    )


# ---- the pack ----------------------------------------------------------------------------------


def pack(w, who_="b"):
    r = call(w, who_, "GET", "/api/team/onboarding")
    assert r.status_code == 200, r.text
    return r


def seed_pack(w):
    for i, title in enumerate(("First choice", "Second choice", "Third choice")):
        make(w, "ops", f"d{i}", title, "decision")
    make(w, "ops", "busy", "Busy page")
    make(w, "ops", "quiet", "Quiet page")
    make(w, "ops", "old", "Old page")
    make(w, "hr", "hrd", f"{SECRET} decision", "decision")
    write(w, "ops", "d0", "chose A", "c", days_ago=5)
    write(w, "ops", "d1", "chose B", "c", days_ago=2)
    write(w, "ops", "d2", "chose C", "d", days_ago=100)  # outside the window
    for i in range(3):
        write(w, "ops", "busy", f"busy {i}", "c", days_ago=10)
    write(w, "ops", "quiet", "quiet 0", "d", days_ago=10)
    write(w, "ops", "old", "old 0", "d", days_ago=95)
    write(w, "hr", "hrd", "hr secret line", "e", days_ago=1)
    spaces.refresh(w.root)


def test_the_pack_lists_only_readable_spaces(w):
    seed_pack(w)
    out = pack(w).json()["spaces"]
    assert [s["space"] for s in out] == ["ops"]
    assert out[0]["space_name"] == "Ops" and out[0]["stewards"] == ["Alice"]
    text = pack(w).text
    for leak in ("Layoff", "@hr/", "Root", "hrd"):
        assert leak not in text
    both = pack(w, "a").json()["spaces"]  # the control
    assert [s["space"] for s in both] == ["hr", "ops"] and "Root" in json.dumps(both)


def test_decisions_come_newest_first_and_the_window_is_90_days(w):
    seed_pack(w)
    s = pack(w).json()["spaces"][0]
    assert [d["ref"] for d in s["decisions"]] == ["@ops/d1", "@ops/d0", "@ops/d2"]
    assert s["decisions"][0] == {
        "ref": "@ops/d1",
        "title": "Second choice",
        "day": s["decisions"][0]["day"],
    }
    refs = {a["ref"]: a["writes"] for a in s["active"]}
    assert refs == {"@ops/busy": 3, "@ops/d0": 1, "@ops/d1": 1, "@ops/quiet": 1}  # no d2, old
    assert s["active"][0]["ref"] == "@ops/busy"
    assert s["people"] == ["Cleo", "Dora"]  # c: 5 lines in the window, d: 1 (not the old ones)


def test_the_pack_cuts_titles_and_carries_no_body_text(w):
    make(w, "ops", "long", "T" * 300, "decision")
    write(w, "ops", "long", "a body line that must not show", "c")
    spaces.refresh(w.root)
    r = pack(w)
    assert "body line" not in r.text
    assert len(r.json()["spaces"][0]["decisions"][0]["title"]) <= 120


def test_a_member_removed_from_a_space_stops_seeing_it(w):
    seed_pack(w)
    assert [s["space"] for s in pack(w).json()["spaces"]] == ["ops"]
    assert w.store.grants_remove("ops", w.ids["b"])
    assert pack(w).json() == {"spaces": []}
    assert call(w, None, "GET", "/api/team/onboarding").status_code == 401


def test_the_pack_leaves_a_deleted_user_out(w):
    seed_pack(w)
    assert w.store.users_delete(w.ids["d"])
    assert pack(w).json()["spaces"][0]["people"] == ["Cleo"]


# ---- perf --------------------------------------------------------------------------------------


def fill(w, sid, pages, events, rng, word=None):
    path = spaces.space_root(w.root, sid)
    for i in range(pages):
        kind_decision = i % 10 == 0
        text = f"{word if word and i < 40 else 'filler'} page {i}"
        if kind_decision:
            (path / "decisions").mkdir(exist_ok=True)
            (path / "decisions" / f"p{i}.md").write_text(
                f'---\nid: "p{i}"\ntitle: "Page {i}"\nkind: "decision"\nstatus: "accepted"\n'
                f'summary: "{text}"\n---\n# Page {i}\n\n## Notes\n{text}\n',
                "utf-8",
            )
        else:
            plant(path, f"p{i}", f"Page {i}", text, "s")
    with seams.acting_as(access.SYSTEM), pytest.MonkeyPatch.context() as mp:
        # seeding only: each append fsyncs, and the timed request never does; undone on exit
        mp.setattr(os, "fsync", lambda fd: None)
        log = EventLog(Vault(path))
        with log.vault.lock():  # reentrant: each append takes the lock file once, not per event
            for _ in range(events):
                payload = {
                    "kind": "queue_done",
                    "result": "approved",
                    "by": w.ids["a"],
                    "ref": "x",
                    "events": [],
                    "lines": [f"h{rng.random()}"],
                }
                log.append(session="cli", kind="log", source="self", fields={"payload": payload})


@pytest.mark.perf
def test_perf_pack_under_500_ms(w):
    if os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.skip("timing benchmark: run alone with uv run pytest -m perf")
    rng = random.Random(3)
    for k in range(5):
        sid = f"s{k}"
        spaces.create(w.root, w.store, sid, sid.upper(), by=w.ids["a"])
        w.store.grants_add(sid, w.ids["b"], "read", w.ids["a"])
        fill(w, sid, 200, 400, rng)
    spaces.refresh(w.root)
    call(w, "b", "GET", "/api/team/onboarding")  # the first request builds the indexes
    t = time.perf_counter()
    r = call(w, "b", "GET", "/api/team/onboarding")
    ms = (time.perf_counter() - t) * 1000
    print(f"pack: {ms:.0f} ms")
    assert len(r.json()["spaces"]) == 6 and ms < 500


@pytest.mark.perf
def test_perf_who_under_1_s(w):
    if os.environ.get("PYTEST_XDIST_WORKER"):
        pytest.skip("timing benchmark: run alone with uv run pytest -m perf")
    rng = random.Random(4)
    for k in range(2):
        sid = f"s{k}"
        spaces.create(w.root, w.store, sid, sid.upper(), by=w.ids["a"])
        w.store.grants_add(sid, w.ids["b"], "read", w.ids["a"])
        fill(w, sid, 200, 2000, rng, word=WORD)
    spaces.refresh(w.root)
    call(w, "b", "GET", f"/api/team/who?q={WORD}")
    t = time.perf_counter()
    r = call(w, "b", "GET", f"/api/team/who?q={WORD}")
    ms = (time.perf_counter() - t) * 1000
    print(f"who: {ms:.0f} ms, {len(r.json()['pages'])} hits")
    assert len(r.json()["pages"]) == min(20, MAX_HITS) and ms < 1000  # find caps its hits
