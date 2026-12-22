"""The dispatch fold (`keepfold.procedures`): kinds, rates with the procedure prior, order,
abstention, the 90-day window, void and hurt handling, and its determinism."""

import math
import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import procedures
from keepfold.events import EventLog
from keepfold.procedures import Procedure
from keepfold.vault import Vault

TODAY = "2026-12-22"
DESIGN = Procedure(
    "design-an-app",
    "When I ask to design an app or a site.",
    ("skill:brainstorming", "skill:impeccable", "mcp:Claude_Browser/preview_start"),
)


def ev(n, used, task="design an app for a shop", day="2026-12-20", playbook=None, verdict=None):
    payload = {"kind": "skill_use", "used": used, "task": task}
    payload |= {"playbook": playbook} if playbook else {}
    payload |= {"verdict": verdict} if verdict else {}
    return {
        "id": f"e{n:04d}",
        "ts": f"2026-12-20T00:00:{n % 60:02d}Z",
        "day": day,
        "kind": "log",
        "source": "tutor",
        "grader": {"client": "claude-code", "model": "m"},
        "payload": payload,
    }


def void(ref):
    return {"id": f"v{ref}", "ts": "2026-12-21T00:00:00Z", "kind": "void", "ref": ref}


def names(kind):
    return [t.name for t in kind.tools]


def probe_events():
    """The probe's build-app numbers: 33 runs, impeccable in 13, brainstorming in 12, humanizer
    in 8, dataviz in 7; brainstorming comes first in a run that has both."""
    out = []
    for n in range(33):
        used = []
        used += ["skill:superpowers:brainstorming"] if n < 12 else []
        used += ["skill:impeccable"] if 10 <= n < 23 else []
        used += ["skill:humanizer"] if 23 <= n < 31 else []
        used += ["skill:dataviz"] if 5 <= n < 12 else []
        out.append(ev(n, used or ["skill:caveman"], task="build an app for a clinic"))
    return out


def test_the_probe_numbers_put_impeccable_and_brainstorming_first_but_serve_no_tool():
    """13 of 33 and 12 of 33 are under 0.5: the table lists them first in `seen` (honest counts,
    for a line labelled observed) and abstains from calling them usual."""
    [kind] = procedures.dispatch(probe_events(), [], TODAY).values()
    assert kind.runs == 33 and not kind.confirmed
    assert [(t.name, t.uses, t.runs) for t in kind.seen[:2]] == [
        ("skill:impeccable", 13, 33),
        ("skill:superpowers:brainstorming", 12, 33),
    ]
    assert [t.name for t in kind.tools] == []


def test_confirmed_tools_under_half_stay_in_the_written_order_and_log_only_tools_do_not():
    """The owner's own `## Tools` lines are served whatever their rate (13 of 33 is 0.41), in the
    order written; a log-only tool under 0.5 is in `seen`, not in `tools`."""
    proc = Procedure("build", "build an app", ("skill:impeccable", "skill:brainstorming"))
    evs = [{**e, "payload": {**e["payload"], "playbook": "build"}} for e in probe_events()]
    kind = procedures.dispatch(evs, [proc], TODAY)["build"]
    assert kind.confirmed and names(kind) == ["skill:impeccable", "skill:brainstorming"]
    assert all(t.named and t.rate < 0.5 for t in kind.tools)
    assert [t.name for t in kind.seen[:4]] == [
        "skill:impeccable",
        "skill:brainstorming",  # a named tool shows the owner's own spelling
        "skill:humanizer",
        "skill:dataviz",
    ]  # humanizer 8 of 33 and dataviz 7 of 33 are seen, never served


def test_a_log_only_tool_is_served_at_half_after_the_named_ones():
    proc = Procedure("p", "lab report", ("skill:docx", "skill:humanizer"))
    evs = [ev(n, ["skill:dataviz", "skill:docx"], playbook="p") for n in range(4)]
    evs += [ev(9, ["skill:caveman"], playbook="p")]
    kind = procedures.dispatch(evs, [proc], TODAY)["p"]
    # docx and humanizer are named; dataviz is 4 of 5 from the log alone; caveman 1 of 5 is not
    assert names(kind) == ["skill:docx", "skill:humanizer", "skill:dataviz"]
    assert [t.named for t in kind.tools] == [True, True, False]
    assert "skill:caveman" in [t.name for t in kind.seen]


def test_a_procedure_not_passed_in_gives_its_tools_no_pass():
    """An unconfirmed (agent-written) procedure is never passed to `fold`: its runs count as
    log-only and its `## Tools` lines count for nothing."""
    evs = [ev(n, ["skill:b"], playbook="agent-page") for n in range(4)]
    [kind] = procedures.dispatch(evs, [], TODAY).values()
    assert names(kind) == ["skill:b"] and not kind.confirmed and not kind.tools[0].named
    assert procedures.dispatch([], [], TODAY) == {}  # its Tools alone serve nothing


def test_exactly_half_is_served_and_just_under_is_not():
    four = [ev(n, ["skill:a"] + (["skill:b"] if n < 2 else [])) for n in range(4)]
    [kind] = procedures.dispatch(four, [], TODAY).values()
    assert {t.name: t.rate for t in kind.tools} == {"skill:a": 1.0, "skill:b": 0.5}
    assert {t.name: t.cost for t in kind.tools}["skill:b"] == pytest.approx(math.log(2))
    five = [ev(n, ["skill:a"] + (["skill:b"] if n < 2 else [])) for n in range(5)]
    [kind] = procedures.dispatch(five, [], TODAY).values()
    assert names(kind) == ["skill:a"]  # b is 2/5


def test_two_runs_and_no_confirmed_procedure_serve_nothing():
    evs = [ev(n, ["skill:impeccable"]) for n in range(2)]
    assert procedures.dispatch(evs, [], TODAY) == {}
    assert procedures.dispatch(evs + [ev(2, ["skill:impeccable"])], [], TODAY)


def test_a_confirmed_procedure_serves_at_once_and_counts_correct_it():
    [kind] = procedures.dispatch([], [DESIGN], TODAY).values()
    assert kind.id == "design-an-app" and kind.confirmed and kind.runs == 0
    assert names(kind) == list(DESIGN.tools)  # the procedure's own order
    assert {t.rate for t in kind.tools} == {0.5}
    # four runs that never use impeccable: its rate falls to (0 + 3) / (4 + 6) = 0.3, but the
    # owner named it, so it stays; the counts only change its rate and cost
    evs = [ev(n, ["skill:brainstorming"], playbook="design-an-app") for n in range(4)]
    kind = procedures.dispatch(evs, [DESIGN], TODAY)["design-an-app"]
    assert names(kind) == list(DESIGN.tools)
    assert kind.tools[0].rate == pytest.approx(0.7) and kind.tools[1].rate == pytest.approx(0.3)


def test_the_prior_uses_the_procedures_tools_lines():
    body = (
        "# Design\n\n## Cue\nWhen I design an app.\n\n## Tools\n"
        "- skill: impeccable - use for: layout\n- mcp: Claude_Browser/preview_start\n"
        "- agent: savvy-flow:savvy-medium\n- skill: bad name\n- slash: model\n- free text\n"
    )
    p = procedures.procedure("design-an-app", body)
    assert p.cue.strip() == "When I design an app."
    assert p.tools == (
        "skill:impeccable",
        "mcp:Claude_Browser/preview_start",
        "agent:savvy-flow:savvy-medium",
    )


def test_a_task_joins_the_procedure_whose_cue_shares_two_stems():
    evs = [ev(n, ["skill:impeccable"], task="designing an app for a shop") for n in range(3)]
    evs += [ev(9, ["skill:humanizer"], task="app")]  # one stem: not the design kind
    got = procedures.dispatch(evs, [DESIGN], TODAY)
    assert got["design-an-app"].runs == 3
    assert "skill:impeccable" in names(got["design-an-app"])


def test_the_runs_own_playbook_id_wins_over_the_cue():
    evs = [ev(n, ["skill:x"], task="design an app", playbook="other") for n in range(3)]
    got = procedures.dispatch(evs, [DESIGN], TODAY)
    assert got["other"].runs == 3 and got["design-an-app"].runs == 0


def test_unfiled_tasks_group_by_their_two_main_stems():
    evs = [
        ev(n, ["skill:docx"], task=t)
        for n, t in enumerate(
            ["write the lab report", "lab report draft", "report for lab", "plan a trip"]
        )
    ]
    got = procedures.dispatch(evs, [], TODAY)
    [kid] = got
    assert kid.startswith(procedures.UNFILED) and got[kid].runs == 3


def test_order_is_the_median_position_and_a_name_matches_by_its_last_part():
    evs = [
        ev(0, ["skill:superpowers:brainstorming", "skill:impeccable"]),
        ev(1, ["skill:brainstorming", "skill:impeccable"]),
        ev(2, ["skill:impeccable", "skill:superpowers:brainstorming"]),
        ev(3, ["skill:superpowers:brainstorming", "skill:impeccable"]),
    ]
    [kind] = procedures.dispatch(evs, [], TODAY).values()
    assert names(kind) == ["skill:superpowers:brainstorming", "skill:impeccable"]
    assert [t.position for t in kind.tools] == [0, 1] and kind.tools[0].uses == 4


def test_only_the_last_ninety_days_count():
    old = [ev(n, ["skill:a"], day="2026-09-01") for n in range(5)]
    edge = [ev(n + 10, ["skill:b"], day="2026-09-23") for n in range(3)]  # exactly 90 days
    got = procedures.dispatch(old + edge, [], TODAY)
    [kind] = got.values()
    assert names(kind) == ["skill:b"]


def test_a_voided_event_and_a_hurt_run_do_not_count():
    evs = [ev(n, ["skill:a"]) for n in range(3)]
    assert procedures.dispatch(evs + [void("e0001")], [], TODAY) == {}
    assert procedures.dispatch([*evs[:2], ev(5, ["skill:a"], verdict="hurt")], [], TODAY) == {}
    ok = procedures.dispatch([*evs, ev(6, ["skill:z"], verdict="hurt")], [], TODAY)
    assert names(next(iter(ok.values()))) == ["skill:a"]


def test_plumbing_and_bad_names_in_a_hand_edited_log_are_dropped():
    evs = [ev(n, ["mcp:savvy-progress/step", "skill:a", "skill:bad name"]) for n in range(3)]
    [kind] = procedures.dispatch(evs, [], TODAY).values()
    assert names(kind) == ["skill:a"]


def test_the_whole_sequence_counts_only_from_ten_runs():
    seq = ["skill:a", "skill:b"]
    nine = [ev(n, seq) for n in range(9)]
    assert next(iter(procedures.dispatch(nine, [], TODAY).values())).usual == ((), 0)
    ten = [*nine, ev(9, seq)]
    assert next(iter(procedures.dispatch(ten, [], TODAY).values())).usual == (tuple(seq), 10)


def test_top_keeps_the_best_rates_in_usual_order():
    evs = [
        ev(n, ["skill:a", "skill:b", "skill:c"] if n < 4 else ["skill:a", "skill:c"])
        for n in range(8)
    ]
    [kind] = procedures.dispatch(evs, [], TODAY).values()
    # b and c both sit at position 1: the better rate goes first
    assert names(kind) == ["skill:a", "skill:c", "skill:b"]
    assert [t.name for t in kind.top(2)] == ["skill:a", "skill:c"]
    assert [t.name for t in kind.top(3)] == names(kind)


def test_cached_runs_equals_runs_and_follows_a_void(root):
    log = EventLog(Vault(root))
    for _ in range(3):
        log.append(
            session="cli",
            kind="log",
            source="tutor",
            fields={"payload": {"kind": "skill_use", "used": ["skill:a"]}},
        )
    first = procedures.cached_runs(log.view())
    assert first == procedures.runs(log.iter_events()) and len(first) == 3
    victim = next(iter(log.iter_events()))["id"]
    log.append(session="cli", kind="void", source="tutor", fields={"ref": victim})
    assert len(procedures.cached_runs(log.view())) == 2


# ---- properties ---------------------------------------------------------------------------

NAMES = ["skill:a", "skill:b", "skill:superpowers:b", "mcp:m/x", "agent:q"]
TASKS = ["design an app", "design a site", "write lab report", "", "lab report"]


@st.composite
def worlds(draw):
    n = draw(st.integers(0, 14))
    evs = [
        ev(
            i,
            draw(st.lists(st.sampled_from(NAMES), min_size=1, max_size=4, unique=True)),
            task=draw(st.sampled_from(TASKS)),
            day=draw(st.sampled_from(["2026-12-20", "2026-10-01", "2026-09-23"])),
            playbook=draw(st.sampled_from([None, None, "design-an-app", "p2"])),
            verdict=draw(st.sampled_from([None, None, "helped", "hurt"])),
        )
        for i in range(n)
    ]
    procs = draw(
        st.sampled_from([[], [DESIGN], [DESIGN, Procedure("p2", "lab report", ("skill:a",))]])
    )
    return evs, procs


@settings(max_examples=80, deadline=None)
@given(worlds(), st.integers(0, 10**6))
def test_shuffling_the_events_never_changes_the_table(world, seed):
    evs, procs = world
    shuffled = random.Random(seed).sample(evs, len(evs))
    again = random.Random(seed).sample(procs, len(procs))
    assert procedures.dispatch(shuffled, again, TODAY) == procedures.dispatch(evs, procs, TODAY)


@settings(max_examples=80, deadline=None)
@given(worlds(), st.data())
def test_a_voided_event_changes_nothing_and_rates_stay_in_range(world, data):
    evs, procs = world
    base = procedures.dispatch(evs, procs, TODAY)
    extra = ev(99, data.draw(st.lists(st.sampled_from(NAMES), min_size=1, unique=True)))
    assert procedures.dispatch([*evs, extra, void("e0099")], procs, TODAY) == base
    for kind in base.values():
        assert all(0 <= t.rate <= 1 and t.cost >= 0 and t.uses <= t.runs for t in kind.tools)


def test_a_kind_keeps_its_runs_with_their_event_ids_and_a_hurt_run_is_not_one():
    evs = [ev(n, ["skill:impeccable"], verdict="hurt" if n == 3 else None) for n in range(4)]
    [kind] = procedures.dispatch(evs, [], TODAY).values()
    assert [r.id for r in kind.members] == ["e0000", "e0001", "e0002"] and kind.runs == 3


def test_tool_name_reads_one_tools_line_and_a_kind_carries_its_newest_task():
    assert procedures.tool_name("- skill: impeccable - use for: polish") == "skill:impeccable"
    assert procedures.tool_name("* mcp:figma") == "mcp:figma"
    assert procedures.tool_name("- skill: keepfold") is None  # plumbing
    assert procedures.tool_name("- use the force") is None
    events = [ev(n, ["skill:a"], task=f"tidy desk {n}", day=f"2026-12-{10 + n}") for n in range(3)]
    [kind] = procedures.dispatch(events, [], TODAY).values()
    assert kind.task == "tidy desk 2"
