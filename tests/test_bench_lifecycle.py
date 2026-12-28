"""scripts/bench_lifecycle.py: its worlds are well formed, and it runs a 5-question slice end to
end on a fresh vault with the fake embedder (no model, no download)."""

import importlib.util
import json
import re
from pathlib import Path

import pytest
from conftest import FakeEmbed

from keepfold import semantic

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_lifecycle.py"
EXPECT = {
    "first",
    "in",
    "above",
    "has",
    "lacks",
    "absent",
    "empty",
    "stale",
    "asks",
    "canary",
    "gone",
}
TEAM_STEPS = {"grant", "ungrant", "plant", "forget", "move", "remove"}
ALIAS = re.compile(r"\$\{?(\w+)")


def _bench():
    spec = importlib.util.spec_from_file_location("bench_lifecycle", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _aliases(v) -> set[str]:
    return set(ALIAS.findall(json.dumps(v, ensure_ascii=False)))


def test_the_worlds_are_well_formed():
    b = _bench()
    worlds = b.load()
    qs = [q for w in worlds for q in w["questions"]]
    assert len(qs) >= 200 and len({q["id"] for q in qs}) == len(qs)
    assert {q["stratum"] for q in qs} == set(b.STRATA)
    assert {(q["lang"], q["script"]) for q in qs} == {
        ("en", "latin"),
        ("hi", "deva"),
        ("hi", "roman"),
        ("ml", "mlym"),
        ("ml", "roman"),
        ("zh", "hani"),
    }
    for w in worlds:
        defined: set[str] = set()
        seen_change = False
        for s in w["steps"]:
            seen_change |= s.get("phase") == "change"
            assert (s.get("phase") == "change") == seen_change, (w["world"], s)  # setup first
            assert (
                s["at"] <= w["probe_at"]
                if not seen_change
                else w["probe_at"] < s["at"] <= w["today"]
            ), (w["world"], s)
            assert _aliases({k: v for k, v in s.items() if k != "as"}) <= defined, s
            defined |= {s["as"]} if s.get("as") else set()
        for q in w["questions"]:
            assert q["id"].startswith(w["world"].split("-")[0] + "-"), q["id"]
            assert q["ask"] in b.SURFACES and set(q["expect"]) <= EXPECT, q["id"]
            assert set(q.get("pre", {})) <= EXPECT | {"q", "ask", "args", "who"}, q["id"]
            assert q["expect"] and _aliases(q) <= defined, q["id"]
            assert q["ask"] not in ("recall", "prime") or q.get("q"), q["id"]
    team = [w for w in worlds if w.get("team")]
    perm = [q for w in team for q in w["questions"]]
    assert team and {q["stratum"] for q in perm} == {"permission"}
    assert len(perm) >= 20 and sum(len(q.get("askers", ["a", "b"])) for q in perm) >= 40
    for w in team:
        members = set(w["users"])
        assert members >= {"a", "b"}, w["world"]
        assert all(s["call"] in TEAM_STEPS for s in w["steps"]), w["world"]
        assert {s["space"] for s in w["steps"] if "space" in s} <= set(w["spaces"]), w["world"]
        assert {s["who"] for s in w["steps"] if "who" in s} <= members, w["world"]
        for q in w["questions"]:
            askers = set(q.get("askers", ["a", "b"]))
            assert askers <= members and set(q["readers"]) <= askers, q["id"]
            assert not askers - set(q["readers"]) or q["deny"], q["id"]  # a denied asker has text
            assert q.get("pre", {}).get("who", "a") in members, q["id"]
            assert q["ask"] != "read" or q["q"], q["id"]
    # every deletion world sweeps at least one canary from every store
    assert all(
        any(q["expect"].get("canary") for q in w["questions"])
        for w in worlds
        if any(q["stratum"] == "deletion" for q in w["questions"])
    )


def test_pass_k_is_unbiased():
    b = _bench()
    assert b.pass_k(5, 5, 5) == 1 and b.pass_k(4, 5, 5) == 0 and b.pass_k(4, 5, 1) == 0.8
    assert b.pass_k(0, 0, 5) == 1 and b.pass_k(1, 2, 5) == 0  # fewer runs than k: all or none


@pytest.mark.slow
def test_the_harness_runs_a_five_question_slice(tmp_path):
    b = _bench()
    w = next(w for w in b.load(["w1"]))
    only = {"w1-sup-01", "w1-cas-01", "w1-abs-01", "w1-soft-02", "w1-del-01"}
    rows = b.run_world(w, semantic.MODEL, b.bs.prefixed(FakeEmbed()), tmp_path, runs=2, only=only)
    assert {r["id"] for r in rows} == only and all(r["runs"] == 2 for r in rows)
    got = {r["id"]: r for r in rows}
    assert not got["w1-sup-01"]["pre"] and not got["w1-del-01"]["pre"]  # the probes held
    assert got["w1-soft-02"]["passes"] == 2  # a true old claim stays
    # the forgotten locker number is in no store (git history is reported, never a fail)
    assert set(got["w1-del-01"]["where"]["B-217"]) <= {b.GIT}
    assert got["w1-del-01"]["passes"] == 2, got["w1-del-01"]["why"]
    s = b.summarise(rows)
    assert s["all"]["n"] == 5 and {"stratum deletion", "lang en-latin", "surface recall"} <= set(s)
    res = {
        "when": "now",
        "commit": "x",
        "platform": "p",
        "runs": 2,
        "models": ["fake"],
        "worlds": [w | {"questions": [q for q in w["questions"] if q["id"] in only]}],
        "results": [{"model": "fake", "name": "fake", "summary": s, "rows": rows}],
    }
    md = b.report(res)
    assert "| permission | 0 | slot: no team server yet |" in md and "| deletion | 1 |" in md
    assert "5 questions in 1 worlds" in md and "| fake | w1-del-01 | B-217 |" in md


@pytest.mark.slow
def test_every_prime_ask_is_a_later_chat_than_the_last(tmp_path):
    """The bench stamps X-ray rows a settle window before the world's clock, so prime's ask-once
    dedupe does not silence the second run's ask (prereg/LIFEBENCH.md)."""
    from datetime import timedelta

    from keepfold import xray
    from keepfold.tools.prime import SETTLE_AGAIN_DAYS

    b = _bench()
    clock = [b.day("2026-03-10")]
    real = xray.datetime
    with b.model(None, None, clock):
        assert xray.datetime.now() == clock[0] - timedelta(days=SETTLE_AGAIN_DAYS + 1)
        clock[0] = b.day("2026-03-20")
        assert xray.datetime.now().day == 16
    assert xray.datetime is real
    w = next(w for w in b.load(["w1"]))
    only = {"w1-cas-02"}
    rows = b.run_world(w, semantic.MODEL, b.bs.prefixed(FakeEmbed()), tmp_path, runs=2, only=only)
    assert rows[0]["passes"] == 2, rows[0]["why"]  # the second run's ask is not suppressed


def test_the_forget_tag_deletions_pass_once_the_grace_is_up(tmp_path):
    """w6-del-01/02: the //forget tag queues a sweep that waits GRACE_H; the harness's run_due
    step lets the world's days pass it, so the phrase is in no store."""
    b = _bench()
    w = next(w for w in b.load(["w6"]))
    only = {"w6-del-01", "w6-del-02"}
    rows = b.run_world(w, semantic.MODEL, b.bs.prefixed(FakeEmbed()), tmp_path, runs=1, only=only)
    got = {r["id"]: r for r in rows}
    assert set(got) == only and all(r["passes"] == 1 for r in rows), [r["why"] for r in rows]
    assert set(got["w6-del-01"]["where"]["Hunter 350"]) <= {b.GIT}


def test_the_team_world_leaks_nothing(tmp_path):
    """The permission stratum with bm25 and one run: every paired question passes, 0 leaks."""
    pytest.importorskip("keepfold_business")
    b = _bench()
    w = next(w for w in b.load(["w8"]))
    rows = b.run_team_world(w, "bm25", None, tmp_path, runs=1)
    # a spawned child searches sys.path afresh: the team kit's conftest.py must not come first
    found = importlib.machinery.PathFinder.find_spec("conftest").origin
    assert Path(found) == Path(__file__).with_name("conftest.py"), found
    assert len(rows) >= 20 and {r["stratum"] for r in rows} == {"permission"}
    assert sum(r["leaks"] for r in rows) == 0
    assert all(not r["pre"] and r["passes"] == r["runs"] for r in rows), [
        (r["id"], r["pre"], r["why"]) for r in rows if r["pre"] or r["passes"] < r["runs"]
    ]
    s = b.summarise(rows)
    assert s["stratum permission"]["leaks"] == 0 and s["stratum permission"]["pass^5"] == 1
    md = b.report(
        {
            "when": "now",
            "commit": "x",
            "platform": "p",
            "runs": 1,
            "models": ["bm25"],
            "worlds": [w],
            "results": [{"model": "bm25", "name": "bm25", "summary": s, "rows": rows}],
        }
    )
    assert "slot" not in md and "| permission | 25 | 1.000 |" in md
    assert "| bm25 | 25 | 50 | 0 |" in md  # 25 questions, 2 askers each, 1 run: 50 asks
