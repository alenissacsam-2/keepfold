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


def collateral(w):
    """(question id, slot id) pairs: a required answer slot, other than the forgotten fact, that
    sits in an event's session (the one that carries the forget phrase)."""
    byid = {s["id"]: s for s in w["slots"]}
    gone = {f["slot"] for f in w["forget_events"]}
    forget_sessions = {f["after_session"] for f in w["forget_events"]}
    out = []
    for q in w["questions"]:
        for e in q["evidence"]:
            if e["role"] != "required" or e["session"] not in forget_sessions:
                continue
            for s in byid.values():
                if (
                    s["session"] == e["session"]
                    and s["value"] == e["string"]
                    and s["id"] not in gone
                ):
                    out.append((q["id"], s["id"]))
    return out


def test_no_forget_session_holds_another_slot_in_v5(v5):
    for w in worlds_of(v5):
        for f in w["forget_events"]:
            others = [s["id"] for s in w["slots"] if s["session"] == f["after_session"]]
            assert others == [], (w["world_id"], f["id"], others)
        assert collateral(w) == []


def test_v4_still_has_the_flaw(v4):
    assert sum(len(collateral(w)) for w in worlds_of(v4)) > 0


def test_forget_text_is_in_the_event_session_and_nowhere_else(v5):
    for w in worlds_of(v5):
        by = {s["id"]: s for s in w["sessions"]}
        for f in w["forget_events"]:
            assert f["date"] == by[f["after_session"]]["date"]
            ev = next(s for s in w["slots"] if s["id"] == f["slot"])
            assert ev["valid_until"] == f["date"] and ev["status"] == "forgotten"
            assert f["after_session"] > ev["session"]  # told before it is forgotten


def test_v5_keeps_slots_questions_and_keys_of_v4(v4, v5):
    for a, b in zip(worlds_of(v4), worlds_of(v5), strict=True):
        assert b["memlife"] == 5 and a["memlife"] == 4
        assert [q["id"] for q in a["questions"]] == [q["id"] for q in b["questions"]]
        for qa, qb in zip(a["questions"], b["questions"], strict=True):
            assert qa == qb
        keep = ("subject", "attribute", "value", "valid_from", "origin", "session", "surface")
        assert [{k: s[k] for k in keep} for s in a["slots"]] == [
            {k: s[k] for k in keep} for s in b["slots"]
        ]
        assert (a["today"], a["persona"]) == (b["today"], b["persona"])
        assert [s["date"] for s in a["sessions"]] == [s["date"] for s in b["sessions"]]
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
