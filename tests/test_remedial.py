"""Remedial paths: `planner.remedial.route` is a pure fold over `requires`, the states and the
events. A miss on a concept whose prerequisite is weak says "go back to <prerequisite> first"."""

from types import SimpleNamespace as NS

from keepfold.planner import remedial


def cat(**requires):
    """A catalog of concepts: id -> the ids it requires."""
    return NS(entries={c: NS(requires=list(r), title=c.title()) for c, r in requires.items()})


def st(state="solid", passes=2, **kw):
    return NS(state=state, pass_days=passes, last_pass_day=kw.pop("last_pass_day", None), **kw)


def miss(concept, day="2026-12-01", **kw):
    return {
        "id": f"e-{day}-{concept}-{len(kw)}",
        "kind": "grade",
        "verdict": "wrong",
        "object": f"concept:{concept}",
        "day": day,
        **kw,
    }


def route(c, states, events, concept="b", **kw):
    return remedial.route(c, states, events, concept, **kw)


C = cat(a=[], b=["a"])
WEAK = {"a": st("learning", 0)}


def test_a_miss_and_a_never_passed_prerequisite_give_a_route():
    r = route(C, WEAK, [miss("b"), miss("b", "2026-12-02")])
    assert r == remedial.Route("b", 2, (remedial.Step("a", "was never passed"),))
    assert remedial.says(r, {"a": "A"}) == (
        "Go back to A first: missed twice since your last pass; A was never passed"
    )


def test_a_concept_never_touched_has_a_prerequisite_with_no_state():
    assert route(C, {}, [miss("b")]).steps == (remedial.Step("a", "was never passed"),)


def test_no_miss_no_route():
    assert route(C, WEAK, []) is None
    assert route(C, WEAK, [{**miss("b"), "verdict": "correct"}]) is None
    assert route(C, WEAK, [miss("a")]) is None  # a miss on the prerequisite itself is not on b


def test_a_solid_prerequisite_needs_no_going_back():
    assert route(C, {"a": st()}, [miss("b")]) is None
    assert route(C, {"a": st("learning", 2)}, [miss("b")]) is None  # two pass days unlock


def test_only_a_miss_after_the_last_pass_counts():
    states = {**WEAK, "b": st("learning", 1, last_pass_day="2026-12-05")}
    ev = [miss("b", "2026-12-01"), miss("b", "2026-12-05"), miss("b", "2026-12-06")]
    assert route(C, states, ev).misses == 1
    assert route(C, states, ev[:2]) is None


def test_a_stuck_log_and_a_wrong_self_report_count_a_correct_one_does_not():
    def log(**p):
        return {
            "id": str(p),
            "kind": "log",
            "day": "2026-12-01",
            "object": "concept:b",
            "payload": p,
        }

    ev = [log(kind="stuck"), log(kind="self_report", verdict="partial")]
    assert route(C, WEAK, ev).misses == 2
    assert route(C, WEAK, [log(kind="self_report", verdict="correct"), log(kind="touch")]) is None


def test_a_voided_miss_does_not_count():
    ev = [miss("b"), {"id": "v1", "kind": "void", "ref": miss("b")["id"]}]
    assert route(C, WEAK, ev) is None


def test_a_weak_reason_for_each_state():
    for state, passes, recall, why in [
        ("needs_refresh", 3, None, "needs a refresh"),
        ("learning", 1, None, "is not solid yet"),
        ("solid", 2, 0.3, "is likely forgotten"),
    ]:
        states = {"a": st(state, passes, retrievability=recall)}
        assert route(C, states, [miss("b")]).steps[0].why == why


def test_the_root_comes_first_when_prerequisites_chain():
    chain = cat(a=[], b=["a"], c=["b"])
    states = {"a": st("learning", 0), "b": st("learning", 1)}
    assert [s.id for s in route(chain, states, [miss("c")], "c").steps] == ["a"]
    states["a"] = st()  # a holds: b is now the root
    assert [s.id for s in route(chain, states, [miss("c")], "c").steps] == ["b"]


def test_two_roots_at_most_in_requires_order_and_cycles_end():
    wide = cat(a=[], b=[], c=[], d=["a", "b", "c"])
    weak = {k: st("learning", 0) for k in "abc"}
    assert [s.id for s in route(wide, weak, [miss("d")], "d").steps] == ["a", "b"]
    loop = cat(a=["b"], b=["a"])
    assert route(loop, {}, [miss("a")], "a").steps[0].id == "b"


def test_a_prerequisite_the_caller_may_not_name_is_left_out():
    assert route(C, WEAK, [miss("b")], may_name=lambda r: r != "a") is None
    assert route(C, WEAK, [miss("b")], may_name=lambda r: True) is not None


def test_a_concept_not_in_the_catalog_has_no_route():
    assert route(C, WEAK, [miss("zz")], "zz") is None
