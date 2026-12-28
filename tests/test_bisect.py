"""`study.bisect` (X6.2): the bisection state machine on seeded synthetic students (the
experiment's numbers), and the study flow's hook: off changes nothing, on names the weak concept
through ordinary ask and grade events."""

import json
import random

import pytest
from conftest import events, run

from keepfold import taint
from keepfold.planner.bisect import Bisect
from keepfold.tools.keepfold import Keepfold


def hunt(concepts, unknown, slip, guess, rng, probes=1):
    """Bisect a failed item; a probe passes with 1 - slip per known, guess per unknown concept."""
    b = Bisect(concepts, probes)
    while b.probe:
        p = 1.0
        for c in b.probe:
            p *= guess if c in unknown else 1 - slip
        b.record(rng.random() < p)
    return b.culprit


def accuracy(slip, guess, culprits, probes=1, n=4000):
    rng = random.Random(62)
    hit = 0
    for _ in range(n):
        cs = list(range(rng.randint(3, 6)))
        unknown = set(rng.sample(cs, culprits))
        hit += hunt(cs, unknown, slip, guess, rng, probes) in unknown
    return hit / n


def test_noise_free_bisection_always_finds_the_culprit():
    assert accuracy(0, 0, 1) == accuracy(0, 0, 2) == 1.0


@pytest.mark.parametrize(
    ("slip", "guess", "culprits", "want"),
    [(0.05, 0.1, 1, 0.83), (0.05, 0.1, 2, 0.93), (0.1, 0.2, 1, 0.68), (0.1, 0.2, 2, 0.86)],
)
def test_noisy_bisection_matches_the_experiment(slip, guess, culprits, want):
    assert accuracy(slip, guess, culprits) == pytest.approx(want, abs=0.03)


def test_two_probes_per_half_need_both_to_pass():
    b = Bisect(["a", "b", "c", "d"], probes=2)
    assert b.probe == ["a", "b"]
    b.record(True)
    assert b.probe == ["a", "b"]  # still the same half
    b.record(True)
    assert b.probe == ["c"] and b.culprit is None  # left clean: the culprit is in c, d
    b.record(False)
    assert b.culprit == "c" and b.probe is None


def ask_grade(root, concept, also, verdict, answer="x"):
    out = {}

    async def body(call):
        await call("keepfold_start", {"model": "m", "mode": "learn"})
        ask = {"concept": concept, "item_type": "recall", "question": f"q {answer}"}
        a = await call("keepfold_ask", {**ask, "also": also} if also else ask)
        out["grade"] = await call(
            "keepfold_grade",
            {"item_id": a["item_id"], "learner_answer": answer, "verdict": verdict},
        )

    run(root, body)
    return out["grade"]


def test_flag_off_a_failed_multi_concept_grade_is_unchanged(root):
    out = ask_grade(root, "two-pointers", ["arrays-basics"], "wrong")
    assert not {"bisect_probe", "bisect_culprit"} & out.keys()
    assert out["next"] == "Teach the gap briefly, then re-test with a new keepfold_ask."


def test_flag_on_probes_halves_then_names_the_weak_concept(root):
    out = {}

    async def body(call):
        await call("keepfold_start", {"model": "m", "mode": "learn"})
        grade = lambda a, v: call(  # noqa: E731
            "keepfold_grade", {"item_id": a["item_id"], "learner_answer": "x", "verdict": v}
        )
        item = {"item_type": "recall", "question": "q"}
        a = await call(
            "keepfold_ask", {"concept": "two-pointers", "also": ["arrays-basics"], **item}
        )
        first = await grade(a, "wrong")
        a = await call("keepfold_ask", {"concept": first["bisect_probe"][0], **item})
        out["first"], out["last"] = first, await grade(a, "wrong")

    with taint.pinned({"study": {"bisect": True}}):
        run(root, body)
    first, last = out["first"], out["last"]
    assert (
        first["bisect_probe"] == ["two-pointers"]
        and "keepfold_ask concept=two-pointers" in first["next"]
    )
    assert last["bisect_culprit"] == "two-pointers" and "bisect_probe" not in last
    assert [e["kind"] for e in events(root) if e["kind"] in ("ask", "grade")] == [
        "ask",
        "grade",
    ] * 2


def test_flag_on_leaves_a_single_concept_or_right_answer_alone(root):
    with taint.pinned({"study": {"bisect": True}}):
        single = ask_grade(root, "two-pointers", None, "wrong")
    assert "bisect_probe" not in single and single["next"].startswith("Teach the gap")


def test_flag_on_the_same_concept_twice_is_one_concept_and_starts_no_narrowing(root):
    """NITFIX N2: `also` repeating the primary leaves one concept: no probe to run, so no
    "found by probing" culprit line."""
    with taint.pinned({"study": {"bisect": True}}):
        out = ask_grade(root, "two-pointers", ["two-pointers"], "wrong")
    assert "bisect_culprit" not in out and "bisect_probe" not in out
    assert "found by probing" not in out["next"]


def test_flag_on_probe_never_names_a_concept_the_client_may_not_see(root, monkeypatch):
    """SECREV6 L4: an ask's `also` can hold a concept hidden from this client by the time it
    grades; the narrowing starts from the visible concepts only, so no hidden id is echoed."""
    out = {}

    async def body(call):
        await call("keepfold_start", {"model": "m", "mode": "learn"})
        a = await call(
            "keepfold_ask",
            {
                "concept": "two-pointers",
                "also": ["arrays-basics"],
                "item_type": "recall",
                "question": "q",
            },
        )
        monkeypatch.setattr(Keepfold, "_hidden", lambda self: {"arrays-basics"})
        out["grade"] = await call(
            "keepfold_grade", {"item_id": a["item_id"], "learner_answer": "x", "verdict": "wrong"}
        )

    with taint.pinned({"study": {"bisect": True}}):
        run(root, body)
    assert "arrays-basics" not in json.dumps(out["grade"])
    assert "bisect_probe" not in out["grade"]  # one visible concept left: nothing to narrow


def test_a_keyed_grade_retry_repeats_the_probe_and_does_not_step_again(root):
    """A keyed retry that reaches the hook (the app and the CLI call it directly: no MCP replay
    cache) returns the first event: the step must not run twice, and the reply keeps its lines."""
    from keepfold.vault import Vault

    with taint.pinned({"study": {"bisect": True}}):
        k = Keepfold(Vault(root))
        k.keepfold_start(model="m", mode="learn")
        item = {"item_type": "recall", "question": "q", "learner_answer": "x", "verdict": "wrong"}
        first = k.keepfold_grade(concept="two-pointers", also=["arrays-basics"], key="k1", **item)
        probe = {"concept": first["bisect_probe"][0], "key": "k2", **item}
        done = k.keepfold_grade(**probe)
        retry = k.keepfold_grade(**probe)
    assert done["bisect_culprit"] == "two-pointers"
    assert retry["bisect_culprit"] == "two-pointers"  # the first reply's lines, not a lost probe
    assert retry["next"] == done["next"]
