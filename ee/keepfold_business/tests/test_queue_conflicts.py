"""The queue's conflict check (kb/queue.py): its cost, the "clashes with the page" flag of an
approved add, two proposes landing together, and the decision record of an edited approval
(review 7 Dec late, findings 2, 3, 4 and 9)."""

from __future__ import annotations

import json
import random
import time

import pytest
from keepfold_business import access, queue
from test_queue import World, read_events

from keepfold import review, seams

PAGE = "pg"
P = {"id": PAGE, "op": "append_to_section", "target": "Notes"}
BASE = "The team uses Postgres for storage"
NO = "The team never uses Postgres for storage"


@pytest.fixture
def w(team_root):
    return World(team_root)


@pytest.fixture
def page(w):
    with seams.acting_as(access.SYSTEM):
        w.vault().create_note("note", PAGE, {"title": "Pg"}, f"# Pg\n\n## Notes\n- {BASE}\n")
    return w


def patch(text):
    return {**P, "text": text}


def pend(w):
    return {r["id"]: r for r in queue.pending(w.root, w.view(w.a), "ops")}


def stored(w, qid):
    return json.loads((w.ops / ".keepfold" / "queue" / f"{qid}.json").read_text("utf-8"))


def approve(w, qid, **kw):
    return queue.approve(w.root, w.view(w.a), "ops", qid, **kw)


def decided(w):
    return [
        e["payload"]
        for e in read_events(w)
        if (e.get("payload") or {}).get("kind") == queue.DECISION
    ]


# ---- #2: the check is near-linear in the open lines -------------------------------------------


def brute(mine, rows, key):
    """What the queue did before the index: every line of mine against every line of theirs."""
    out = []
    for r in rows:
        if r["id"] != "me" and queue._group(r) == key:
            c = next(((a, b) for a in mine for b in queue._texts(r) if review.opposed(a, b)), None)
            if c:
                out.append({"with": r["id"], "yours": c[0], "line": c[1]})
    return out


def test_the_indexed_check_finds_what_the_pairwise_check_finds(w):
    rnd = random.Random(7)
    subj = ["the team", "the service", "backups", "deploys"]
    verb = ["uses cache", "runs nightly", "ships on friday", "reads logs"]

    def line():
        s = f"{rnd.choice(subj)} {'never ' if rnd.random() < 0.4 else ''}{rnd.choice(verb)}"
        return f"- {s}{rnd.choice(['', ' now', ' again'])}"

    def rec(i):
        text = "\n".join(line() for _ in range(rnd.randint(1, 6)))
        return {"id": f"r{i}", "tool": "keepfold_patch", "args": patch(text)}

    rows = [rec(i) for i in range(40)]
    clashing = 0
    for i in range(30):
        me = {**rec(100 + i), "id": "me"}
        want = brute(queue._texts(me), rows, queue._group(me))
        clashing += bool(want)
        with seams.acting_as(access.SYSTEM):  # no page "pg" in this space: only the rivals count
            assert queue.conflicts_for(w.vault(), me, rows) == want
    assert clashing > 5  # the sample does hold clashes, or the check proves nothing


def lines(rnd, n, words):
    return "\n".join("- " + " ".join(rnd.choice(words) for _ in range(6)) for _ in range(n))


def test_a_long_proposal_cannot_stall_the_queue(page):
    rnd, words = random.Random(2), [f"w{i}" for i in range(500)]
    took = []
    for i in range(7):  # before: 0.17 s for the first, 2.1 s for the 7th, ~0.35 s more each
        text = lines(rnd, 420, words)
        t = time.perf_counter()
        got = page.propose((page.b, page.c)[i % 2], tool="keepfold_patch", args=patch(text))
        took.append(time.perf_counter() - t)
        assert got.get("id"), got
    # 50 ms slack: one CI hiccup doubles a 13 ms median; the bug added 350 ms a call
    assert sorted(took[-3:])[1] < 2.5 * sorted(took[:3])[1] + 0.05, took
    assert sorted(took[-3:])[1] < 2.5 * sorted(took[:3])[1], took
    ids = [r["id"] for r in queue.pending(page.root, page.view(page.a), "ops")]
    t = time.perf_counter()
    with seams.acting_as(access.SYSTEM):
        rows = queue._rows("ops", page.vault())
        for r in rows:  # a steward action recomputes it per proposal: reject and approve
            queue.conflicts_for(page.vault(), r, rows)
    assert time.perf_counter() - t < 1.0 and len(ids) == 7


def test_only_the_first_lines_of_a_proposal_are_compared(page):
    filler = "\n".join(f"- Item number {i} is fine and unrelated" for i in range(queue.LINES))
    far = page.propose(page.b, tool="keepfold_patch", args=patch(f"{filler}\n- {NO}"))["id"]
    near = page.propose(page.c, tool="keepfold_patch", args=patch(f"- {NO}\n{filler}"))["id"]
    got = pend(page)
    assert got[far]["conflicts"] == []  # line 41: past the documented bound
    assert [c["with"] for c in got[near]["conflicts"]] == ["page"]


def test_each_propose_costs_the_same_with_200_open_rivals(page, monkeypatch):
    monkeypatch.setattr(queue, "PER_PROPOSER", 10_000)
    rnd, words = random.Random(5), [f"w{i}" for i in range(60)]
    took, work, calls = [], [], []
    real_key, real_opposed = queue._key, queue.review.opposed
    monkeypatch.setattr(queue, "_key", lambda ln: calls.append(1) or real_key(ln))
    monkeypatch.setattr(queue.review, "opposed", lambda a, b: calls.append(1) or real_opposed(a, b))
    for i in range(200):
        text = (
            lines(rnd, 8, words) + f"\n- Item {i}: the service {'never ' if i % 2 else ''}"
            f"uses cache tier {i % 7}"
        )
        before = len(calls)
        t = time.perf_counter()
        got = page.propose(page.b, tool="keepfold_patch", args=patch(text))
        took.append(time.perf_counter() - t)
        work.append(len(calls) - before)
        assert got.get("id"), got
    # a fixed bound for the proposes, a busy PC included: the third slowest, since a stall of
    # the scheduler or the collector hits one or two calls (one 3 s call among 0.05 s ones)
    assert sorted(took)[-3] < 1.5, sorted(took)[-3:]
    # "the same cost" is that a propose does work per rival line, never per pair of lines or per
    # pair of proposals: the key lookups and comparisons it makes are 18 a rival (9 lines each
    # side; comparing line by line would be 81), and 2.0x as many at 199 rivals as at 100 (a
    # rescan per rival would be 4x). Counted, not timed: a propose's wall time is a fixed part
    # (lock, write) plus the scan of the rivals, and their ratio is the machine's (1.3x on a
    # slow disk, 4.3x on CI's fast one) while the work per rival is the same.
    assert work[-1] < 2.5 * work[100] and work[-1] <= 20 * 199, (work[100], work[-1])


# ---- #3: an approved add's "clashes with the page" flag shows ---------------------------------


def two_adds(w):
    a = w.propose(
        w.b, args={"kind": "note", "title": "Storage choice", "fields": {"summary": BASE}}
    )["id"]
    b = w.propose(w.c, args={"kind": "note", "title": "DB pick", "fields": {"summary": NO}})["id"]
    return a, b


def test_a_second_add_clashing_with_the_first_ones_page_shows_the_flag(w):
    a, b = two_adds(w)
    assert [c["with"] for c in pend(w)[b]["conflicts"]] == [a]
    assert approve(w, a)["ok"]
    got = pend(w)[b]["conflicts"]
    assert [c["with"] for c in got] == ["page"] and got[0]["page"] == "storage-choice"
    assert got[0]["line"] == BASE and got[0]["yours"] == NO
    assert [d["ref"] for d in decided(w)] == [a]  # only a's, which had b as its rival
    out = approve(w, b, reason="Reviewed")
    assert out["ok"]
    mine = [d for d in decided(w) if d["ref"] == b]
    assert len(mine) == 1 and mine[0]["outcome"] == "approved" and mine[0]["page_lines"]
    assert mine[0]["page"] == out["result"]["id"]


def test_the_flag_survives_a_refresh(w):
    a, b = two_adds(w)
    approve(w, a)
    with seams.acting_as(access.SYSTEM):
        queue.refresh(w.vault())
    assert stored(w, b)["conflicts"] == [{"with": "page"}]
    assert [c["with"] for c in pend(w)[b]["conflicts"]] == ["page"]


# ---- #4: two proposes landing together keep both conflict refs --------------------------------


def check_refs_after_two_proposes(page, r, a, c):
    assert {x["with"] for x in stored(page, r)["conflicts"]} == {a, c}  # not just the later write
    queue.reject(page.root, page.view(page.a), "ops", a)
    got = pend(page)
    assert [x["with"] for x in got[r]["conflicts"]] == [c]  # r still names c ...
    assert [x["with"] for x in got[c]["conflicts"]] == [r, "page"]  # ... as c names r (and BASE)


def test_a_propose_that_lands_in_the_gap_does_not_lose_the_other_ones_ref(page, monkeypatch):
    r = page.propose(page.b, tool="keepfold_patch", args=patch(f"- {BASE}"))["id"]
    real, landed = queue._like, {}

    def like_while_a_rival_lands(*args, **kw):  # the review's seam: between the two proposes' steps
        if not landed:
            landed["c"] = None  # the rival's own propose calls this too
            landed["c"] = page.propose(page.c, tool="keepfold_patch", args=patch(f"- {NO}."))["id"]
        return real(*args, **kw)

    monkeypatch.setattr(queue, "_like", like_while_a_rival_lands)
    a = page.propose(page.c, tool="keepfold_patch", args=patch(f"- {NO}"))["id"]
    monkeypatch.undo()
    check_refs_after_two_proposes(page, r, a, landed["c"])


def test_a_propose_started_while_another_writes_waits_for_it(page, monkeypatch):
    import threading

    r = page.propose(page.b, tool="keepfold_patch", args=patch(f"- {BASE}"))["id"]
    real, seen, late = queue._event, {}, {}

    def event_with_a_rival_starting(vault, kind, *args, **kw):
        if kind == "queued" and not seen:  # inside the first propose's locked step
            seen["t"] = threading.Thread(
                target=lambda: late.update(
                    c=page.propose(page.c, tool="keepfold_patch", args=patch(f"- {NO}."))["id"]
                )
            )
            seen["t"].start()
            time.sleep(0.5)
            seen["alive"] = seen["t"].is_alive()  # it must be waiting, not writing r beside us
        return real(vault, kind, *args, **kw)

    monkeypatch.setattr(queue, "_event", event_with_a_rival_starting)
    a = page.propose(page.c, tool="keepfold_patch", args=patch(f"- {NO}"))["id"]
    seen["t"].join(30)
    monkeypatch.undo()
    assert seen["alive"] and not seen["t"].is_alive() and late.get("c")
    check_refs_after_two_proposes(page, r, a, late["c"])


# ---- #9: the decision follows the edited call -------------------------------------------------


def test_an_edit_that_removes_the_clash_logs_no_decision(page):
    a = page.propose(page.b, tool="keepfold_patch", args=patch(f"- {NO}"))["id"]
    assert [c["with"] for c in pend(page)[a]["conflicts"]] == ["page"]
    assert approve(page, a, edits={"text": "- Backups run nightly"})["ok"]
    assert decided(page) == []


def test_an_edit_that_adds_a_clash_logs_a_decision(page):
    a = page.propose(page.b, tool="keepfold_patch", args=patch("- Backups run nightly"))["id"]
    assert pend(page)[a]["conflicts"] == []
    assert approve(page, a, edits={"text": f"- {NO}"}, reason="Steward's call")["ok"]
    (d,) = decided(page)
    assert d["ref"] == a and d["outcome"] == "approved" and d["page"] == PAGE
    assert d["page_lines"] and d["reason"] == "Steward's call"


def test_an_edited_add_is_judged_against_the_other_open_proposals_too(w):
    rival = w.propose(
        w.b, args={"kind": "note", "title": "Storage choice", "fields": {"summary": BASE}}
    )["id"]
    a = w.propose(
        w.c,
        args={
            "kind": "note",
            "title": "Weekly standup",
            "fields": {"summary": "We meet on Mondays"},
        },
    )["id"]
    assert pend(w)[a]["conflicts"] == []
    out = approve(w, a, edits={"fields": {"summary": NO}})
    assert out.get("ok"), out
    (d,) = decided(w)
    assert d["ref"] == a and d["outcome"] == "approved" and d["others"] == [rival]


def test_changing_what_pending_and_mine_return_leaves_the_queue_unchanged(w):
    # the parsed records are cached; what a caller gets must be its own copy, nested values too
    a = w.propose(
        w.b,
        args={
            "kind": "note",
            "title": "Storage choice",
            "fields": {"tags": ["x"], "meta": {"k": ["v"]}},
        },
    )["id"]
    b = w.propose(
        w.c, args={"kind": "note", "title": "Storage choice two", "fields": {"summary": BASE}}
    )["id"]
    want = json.loads(json.dumps(pend(w)))  # a snapshot that shares nothing with a cache
    got = pend(w)
    got[a]["args"]["fields"]["tags"].append("poison")
    got[a]["args"]["fields"]["meta"]["k"].append("poison")
    got[a]["args"]["title"] = "poison"
    got[a]["looks_like"].append("poison")
    got[b]["conflicts"].append({"with": "poison"})
    assert pend(w) == want
    mine = queue.mine(w.root, w.view(w.b))
    mine[0]["args"]["fields"]["tags"].append("poison")
    assert pend(w) == want
    with seams.acting_as(access.SYSTEM):
        rec = queue._load(w.vault(), w.ops / ".keepfold" / "queue" / f"{a}.json")
        rec["args"]["fields"]["meta"]["k"].append("poison")
    assert pend(w) == want
