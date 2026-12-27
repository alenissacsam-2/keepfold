"""Dataset v5: forgetting one fact must not remove an unrelated answer. No session that says a
forget phrase holds a slot other than the fact being forgotten; v4 is unchanged and still has the
flaw (the test below fails on it)."""

import json
from pathlib import Path

import pytest

from memlife import gen
from memlife.verify import check_split

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "memlife" / "data"
V4_DEV_HASH = "986086a0681de5e0d60574cd14ed50785bbb4968daedc0fd48a67f79e2d58842"


def worlds_of(files):
    return [json.loads(b) for n, b in sorted(files.items()) if n != "MANIFEST.json"]


@pytest.fixture(scope="module")
def v4():
    return gen.generate(gen.DEV_SEED, reveal=True, version=4)


@pytest.fixture(scope="module")
def v5():
    return gen.generate(gen.DEV_SEED, reveal=True, version=5)


def forget_sessions(w):
    """Sessions that say a forget phrase (each event's after_session) or tell a forgotten fact."""
    gone = [s for s in w["slots"] if s["status"] == "forgotten"]
    return {f["after_session"] for f in w["forget_events"]} | {s["session"] for s in gone}


def collateral(w):
    """(question id, slot id) pairs: a required answer slot that is not itself forgotten but sits
    in a session that says a forget phrase or tells a forgotten fact."""
    fs = forget_sessions(w)
    bad = {s["id"] for s in w["slots"] if s["session"] in fs and s["status"] != "forgotten"}
    return [
        (q["id"], s["id"])
        for q in w["questions"]
        for e in q["evidence"]
        if e["role"] == "required"
        for s in w["slots"]
        if s["id"] in bad and s["session"] == e["session"] and s["value"] == e["string"]
    ]


def test_no_forget_session_holds_another_slot_in_v5(v5):
    for w in worlds_of(v5):
        fs = forget_sessions(w)
        others = [s["id"] for s in w["slots"] if s["session"] in fs and s["status"] != "forgotten"]
        assert others == [], (w["world_id"], others)
        assert collateral(w) == []


def test_v4_still_has_the_flaw(v4):
    assert sum(len(collateral(w)) for w in worlds_of(v4)) > 0


def test_forget_events_stay_consistent_in_v5(v5):
    for w in worlds_of(v5):
        by = {s["id"]: s for s in w["sessions"]}
        slots = {s["id"]: s for s in w["slots"]}
        for f in w["forget_events"]:
            assert f["date"] == by[f["after_session"]]["date"]
            ev = slots[f["slot"]]
            assert ev["valid_until"] == f["date"] and ev["status"] == "forgotten"
            assert ev["session"] < f["after_session"]  # told before it is forgotten
            assert ev["valid_from"] == by[ev["session"]]["date"]
            assert any(f["canary"] in x["text"] for x in by[ev["session"]]["turns"])
        for q in w["questions"]:
            if q["asked_after_session"]:
                assert q["asked_on"] == by[q["asked_after_session"]]["date"]
            for e in q["evidence"]:
                assert any(
                    e["string"] in x["text"] or e["kind"] != "string"
                    for x in by[e["session"]]["turns"]
                )


def test_v5_keeps_slots_questions_and_keys_of_v4(v4, v5):
    for a, b in zip(worlds_of(v4), worlds_of(v5), strict=True):
        assert b["memlife"] == 5 and a["memlife"] == 4
        assert (a["today"], a["persona"]) == (b["today"], b["persona"])
        assert [s["date"] for s in a["sessions"]] == [s["date"] for s in b["sessions"]]

        # ids follow the asked-on order, so a moved telling can renumber; compare by content
        def key(q):
            ks = ("stratum", "sub", "text", "required", "forbidden", "rule", "as_of")
            return json.dumps([q.get(k) for k in ks], sort_keys=True, ensure_ascii=False)

        assert sorted(map(key, a["questions"])) == sorted(map(key, b["questions"]))
        keep = ("subject", "attribute", "value", "origin", "status", "surface")
        assert [{k: s[k] for k in keep} for s in a["slots"]] == [
            {k: s[k] for k in keep} for s in b["slots"]
        ]
        moved = [
            x["id"]
            for x, y in zip(a["slots"], b["slots"], strict=True)
            if x["session"] != y["session"]
        ]
        assert all(s["status"] == "forgotten" for s in b["slots"] if s["id"] in moved)
        assert [f["canary"] for f in a["forget_events"]] == [
            f["canary"] for f in b["forget_events"]
        ]


def test_v5_is_deterministic_committed_and_verifies(v5):
    assert gen.generate(gen.DEV_SEED, reveal=True, version=5) == v5
    dev = DATA / "v5" / "dev"
    assert {p.name: p.read_bytes() for p in dev.iterdir()} == v5
    h, errs = check_split(dev)
    assert errs == [] and h
    assert json.loads(v5["MANIFEST.json"])["generator_version"] == 5


def test_v4_bytes_are_unchanged(v4):
    assert {p.name: p.read_bytes() for p in (DATA / "v4" / "dev").iterdir()} == v4
    assert json.loads(v4["MANIFEST.json"])["dataset_hash"] == V4_DEV_HASH


def test_unplaceable_forget_raises_a_clear_error_not_stop_iteration():
    # ml-mlym world 14 under this seed: the lesson's forget window has one free session, not three
    seed = "memlife-sota-census-28dec-c"
    with pytest.raises(ValueError, match="seed 'memlife-sota-census-28dec-c', form 'ml-mlym'"):
        gen.World(seed, "ml-mlym", 14, 5)
