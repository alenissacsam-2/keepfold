"""Mastery from checked answers only: the levels fold's `verified` bit, the Solid rule that needs
one checked pass, a key the model's verdict went against, and the app's spot-check card (GET and
POST /api/study/spotcheck). Made-up vaults only (tests/fixtures/vault_mini)."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _app_helpers import _serve, call

from keepfold import events, levels
from keepfold.events import EventLog
from keepfold.levels import APP_CLIENT, fold, replay
from keepfold.levels.items import _items
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
_local_day = events.local_day
MODEL = {"client": "claude-desktop", "model": "some-model"}
APP = {"client": APP_CLIENT, "model": "self"}
KEY = "Move the pointer on the smaller side"


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(events, "local_day", lambda ts, tz=None: _local_day(ts, UTC))
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    (root / ".keepfold").mkdir(exist_ok=True)
    return EventLog(Vault(root))


def at(day: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, 12, minute, tzinfo=UTC)


def put(log, day, kind="grade", source="tutor", grader=MODEL, minute=0, **fields):
    return log.append(
        session="cli", kind=kind, source=source, grader=grader, now=at(day, minute), fields=fields
    )


def grade(log, concept, day, **extra):
    """One correct application answer at confidence 4 (so two spaced days make Solid)."""
    fields = {"object": f"concept:{concept}", "verdict": "correct", "question": "q", **extra}
    fields = {"item_type": "application", "confidence": 4, **fields}
    return put(log, day, **fields)


def spaced(log, concept, **extra):
    """Pass days 1 and 8: stability >= 10, two pass days, depth and the 7-day gap."""
    return [grade(log, concept, d, **extra) for d in (1, 8)]


def spot(log, day, event, *, verdict="correct", was="correct", grader=APP):
    payload = {"kind": "spot_check", "event": event["id"], "verdict": verdict, "was": was}
    return put(log, day, kind="log", grader=grader, minute=5, payload=payload)


def state(log, concept="c", today="2026-11-08"):
    return fold(log.iter_events(), today)[0][concept]


# ---- which evidence is verified -------------------------------------------------------------


def verified_of(log, today="2026-11-08"):
    return [it.verified for it in _items(list(log.iter_events()), None) if it.verdict]


def test_a_model_only_verdict_is_not_verified(log):
    grade(log, "c", 1)
    assert verified_of(log) == [False]


def test_an_answer_key_match_is_verified(log):
    ask = put(log, 1, kind="ask", object="concept:c", question="q", answer_key=KEY)
    grade(log, "c", 1, ref=ask["id"], learner_answer=f"  {KEY.upper()} ")
    assert verified_of(log) == ["key"]  # the AI app wrote the key: weaker than a click


def test_a_key_the_model_went_against_is_not_verified_and_earns_half_credit(log):
    ask = put(log, 1, kind="ask", object="concept:c", question="q", answer_key=KEY)
    grade(log, "c", 1, ref=ask["id"], learner_answer="Move the bigger side")
    (it,) = [i for i in _items(list(log.iter_events()), None) if i.verdict]
    assert (it.verified, it.verdict) == (False, "partial")


def test_a_wrong_the_key_agrees_with_stays_wrong(log):
    ask = put(log, 1, kind="ask", object="concept:c", question="q", answer_key=KEY)
    grade(log, "c", 1, ref=ask["id"], learner_answer="nope", verdict="wrong")
    (it,) = [i for i in _items(list(log.iter_events()), None) if i.verdict]
    assert it.verdict == "wrong" and it.verified


@pytest.mark.parametrize(
    ("kwargs", "want"),
    [
        ({"source": "external"}, True),
        ({"grader": APP}, True),
        ({"grader": {"client": "keepfold-app (mcp)", "model": "m"}}, False),
        ({"source": "imported"}, False),
        ({"source": "self"}, False),
    ],
)
def test_the_source_decides(log, kwargs, want):
    grade(log, "c", 1, **kwargs)
    assert verified_of(log) == [want]


def test_a_model_logged_problem_status_and_self_report_are_not_verified(log):
    put(log, 1, kind="log", payload={"kind": "problem_status", "status": "solved", "concept": "c"})
    put(
        log,
        1,
        kind="log",
        minute=1,
        payload={"kind": "self_report", "concept": "c", "verdict": "correct"},
    )
    assert verified_of(log) == [False, False]


def test_a_self_report_the_owner_clicked_is_verified(log):
    pl = {"kind": "self_report", "concept": "c", "verdict": "correct"}
    put(log, 1, kind="log", grader=APP, payload=pl)
    assert verified_of(log) == [True]


def test_a_spot_check_the_owner_clicked_verifies_its_grade_but_a_relayed_one_does_not(log):
    g = grade(log, "c", 1)
    spot(log, 2, g, grader=MODEL)  # relayed by a model: proves nothing
    assert verified_of(log) == [False]
    spot(log, 3, g)
    assert verified_of(log) == [True]


def test_a_spot_check_of_a_key_dispute_gives_it_full_credit(log):
    ask = put(log, 1, kind="ask", object="concept:c", question="q", answer_key=KEY)
    g = grade(log, "c", 1, ref=ask["id"], learner_answer="a paraphrase")
    spot(log, 2, g)
    (it,) = [i for i in _items(list(log.iter_events()), None) if i.verdict]
    assert (it.verified, it.verdict) == (True, "correct")


# ---- Solid is checked or AI-graded -----------------------------------------------------------


def test_the_models_word_alone_is_solid_but_ai_graded(log):
    spaced(log, "c")
    st = state(log)
    assert st.stability >= 10 and st.pass_days == 2 and st.gap_pass and st.depth_pass
    assert (st.state, st.ai_only) == ("solid", True)  # nothing waits for a check
    assert levels.label(st) == "Practiced"
    assert levels.gap_note(st) == levels.AI_NOTE


@pytest.mark.parametrize("how", ["key", "app", "external", "spot"])
def test_each_checked_source_gives_solid_checked(log, how):
    if how == "key":
        for d in (1, 8):
            ask = put(log, d, kind="ask", object="concept:c", question="q", answer_key=KEY)
            grade(log, "c", d, ref=ask["id"], learner_answer=KEY)
    elif how == "spot":
        first, _ = spaced(log, "c")
        spot(log, 9, first)
    else:
        spaced(log, "c", **({"grader": APP} if how == "app" else {"source": "external"}))
    st = state(log, today="2026-11-09")
    assert (st.state, st.ai_only) == ("solid", False)
    assert st.key_only == (how == "key")
    assert levels.label(st) == ("Solid (key-checked)" if how == "key" else "Solid")


def test_a_click_beside_key_passes_makes_it_plain_checked(log):
    firsts = []
    for d in (1, 8):
        ask = put(log, d, kind="ask", object="concept:c", question="q", answer_key=KEY)
        firsts.append(grade(log, "c", d, ref=ask["id"], learner_answer=KEY))
    spot(log, 9, firsts[0])
    st = state(log, today="2026-11-09")
    assert (st.key_only, levels.label(st)) == (False, "Solid")


def test_a_spot_check_turns_ai_graded_solid_into_checked_without_moving_the_state(log):
    first, _ = spaced(log, "c")
    assert (state(log).state, state(log).ai_only) == ("solid", True)
    spot(log, 9, first)
    st = state(log, today="2026-11-09")
    assert (st.state, st.ai_only) == ("solid", False)


def test_needs_refresh_keeps_the_ai_graded_flag(log):
    spaced(log, "c")
    st = state(log, today="2030-01-01")
    assert (st.state, st.ai_only) == ("needs_refresh", True)


def test_one_checked_pass_is_enough_beside_ai_graded_ones(log):
    grade(log, "c", 1, source="external")
    grade(log, "c", 8)
    assert state(log).state == "solid"


def test_a_key_dispute_does_not_lift_a_concept_to_solid(log):
    grade(log, "c", 1, source="external")  # one checked pass
    ask = put(log, 8, kind="ask", object="concept:c", question="q", answer_key=KEY)
    grade(log, "c", 8, ref=ask["id"], learner_answer="something else")  # the model passed it
    st = state(log)
    assert st.pass_days == 1 and st.state == "learning" and not st.ai_only  # not lifted
    spot(log, 9, [e for e in log.iter_events() if e["kind"] == "grade"][-1])  # the owner says yes
    assert state(log, today="2026-11-09").state == "solid"


def test_a_no_voids_the_grade_and_the_concept_falls_back(log):
    first, second = spaced(log, "c", source="external")
    assert state(log).state == "solid"
    put(log, 9, kind="void", ref=second["id"])
    assert state(log, today="2026-11-09").state != "solid"


def test_replay_over_a_vault_equals_fold_with_a_spot_check(log):
    first, _ = spaced(log, "c")
    spot(log, 9, first)
    today = "2026-11-09"
    got = replay(log.vault, today)[0]["c"]
    assert (got.state, got.ai_only) == ("solid", False)  # checked by the click
    assert got == fold(log.iter_events(), today)[0]["c"]


# ---- the spot-check card ---------------------------------------------------------------------


def _ago(days: float) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


@pytest.fixture
def root(tmp_path):
    """Two concepts the model passed (one with a key it matched), one the key decided, one app
    grade and a private concept: only the model's two are offered."""
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    lg = EventLog(Vault(r))

    def add(kind, concept, ago, **f):
        return lg.append(
            session="cli",
            kind=kind,
            source="tutor",
            grader=f.pop("grader", MODEL),
            now=_ago(ago),
            fields={"object": f"concept:{concept}", **f},
        )

    a = add(
        "ask", "two-pointers", 3, question="Why [two](http://evil.test) pointers?", answer_key=KEY
    )
    add(
        "grade",
        "two-pointers",
        3,
        ref=a["id"],
        verdict="correct",
        learner_answer="some words",
        question="q1",
    )
    add("grade", "arrays-basics", 2, verdict="correct", learner_answer="indexing", question="q2")
    b = add("ask", "dsa-basics", 2, question="q3", answer_key="42")
    add(
        "grade", "dsa-basics", 2, ref=b["id"], verdict="correct", learner_answer="42", question="q3"
    )
    add(
        "grade", "recursion", 1, verdict="correct", learner_answer="mine", question="q4", grader=APP
    )
    add("grade", "secret-diary", 1, verdict="correct", learner_answer="dear", question="q5")
    return r


@pytest.fixture
def served(root):
    srv, app = _serve(root)
    yield app
    srv.shutdown()
    srv.server_close()


def _cards(served):
    return call(served, "GET", "/api/study/spotcheck")[1]["cards"]


def _ids(root):
    return {e["id"] for e in EventLog(Vault(root)).iter_events()}


def test_the_card_shows_the_question_the_answer_and_the_key_as_plain_text(served):
    cards = _cards(served)
    assert [c["concept"] for c in cards] == ["arrays-basics", "two-pointers"]  # newest first
    tp = cards[1]
    assert tp["question"] == "q1" and tp["answer"] == "some words" and tp["key"] == KEY
    assert cards[0]["key"] == "" and tp["title"] == "Two pointers"


def test_yes_keeps_the_grade_as_a_checked_pass_stamped_by_the_server(root, served):
    card = _cards(served)[1]
    before = _ids(root)
    code, out, _, _ = call(
        served, "POST", "/api/study/spotcheck", {"id": card["id"], "right": True}
    )
    assert code == 200 and out == {"recorded": True, "left": 1}
    new = [e for e in EventLog(Vault(root)).iter_events() if e["id"] not in before]
    (sc,) = [e for e in new if e["kind"] == "log"]
    assert sc["payload"] == {
        "kind": "spot_check",
        "event": card["id"],
        "verdict": "correct",
        "was": "correct",
    }
    assert sc["grader"]["client"] == APP_CLIENT and {"id", "ts", "day", "source"} <= set(sc)
    assert not [e for e in new if e["kind"] == "void"]
    assert card["id"] in levels.verified_grades(EventLog(Vault(root)).iter_events())
    assert [c["concept"] for c in _cards(served)] == ["arrays-basics"]


def test_no_voids_the_grade_and_records_the_owners_wrong(root, served):
    card = _cards(served)[0]
    assert (
        call(served, "POST", "/api/study/spotcheck", {"id": card["id"], "right": False})[0] == 200
    )
    evs = list(EventLog(Vault(root)).iter_events())
    assert any(e["kind"] == "void" and e["ref"] == card["id"] for e in evs)
    (regrade,) = [e for e in evs if e.get("payload", {}).get("regrade_of") == card["id"]]
    assert regrade["payload"]["verdict"] == "wrong" and regrade["grader"]["client"] == APP_CLIENT
    assert card["id"] not in {c["id"] for c in _cards(served)}


def test_forged_fields_and_unoffered_events_write_nothing(root, served):
    card = _cards(served)[0]
    before = _ids(root)
    for body in (
        {"id": card["id"]},
        {"id": card["id"], "right": "yes"},
        {"id": card["id"], "right": True, "verdict": "wrong"},
        {"id": card["id"], "right": True, "grader": {"client": "x"}},
        {"id": card["id"], "right": True, "source": "external"},
    ):
        assert call(served, "POST", "/api/study/spotcheck", body)[0] == 400, body
    left_out = {"dsa-basics", "recursion", "secret-diary"}  # key-matched, the app's own, private
    for e in EventLog(Vault(root)).iter_events():
        if e["kind"] == "grade" and e["object"].split(":")[1] in left_out:
            code = call(served, "POST", "/api/study/spotcheck", {"id": e["id"], "right": True})[0]
            assert code == 404, e["object"]
    assert call(served, "POST", "/api/study/spotcheck", {"id": "nope", "right": True})[0] == 404
    assert _ids(root) == before


def test_no_more_than_a_few_cards_a_day(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    lg = EventLog(Vault(r))
    for n in range(6):
        lg.append(
            session="cli",
            kind="grade",
            source="tutor",
            grader=MODEL,
            now=_ago(2 - n / 100),
            fields={"object": "concept:two-pointers", "verdict": "correct", "question": f"q{n}"},
        )
    srv, app = _serve(r)
    try:
        for _ in range(3):
            (first, *_) = _cards(app)
            assert (
                call(app, "POST", "/api/study/spotcheck", {"id": first["id"], "right": True})[0]
                == 200
            )
        assert _cards(app) == []  # three answered today: that is the day's share
    finally:
        srv.shutdown()
        srv.server_close()


# ---- outward claims -------------------------------------------------------------------------


def test_readiness_counts_checked_solid_and_practiced_apart(log):
    from keepfold import planner
    from keepfold.catalog import Catalog

    spaced(log, "two-pointers")  # AI-graded Solid: Practiced
    spaced(log, "arrays-basics", source="external")  # checked Solid
    states = fold(log.iter_events(), "2026-11-09")[0]
    cat = Catalog.load(log.vault)
    parts = planner.readiness_parts(
        log.vault, cat, states, {"tests": {"two-pointers": 1, "arrays-basics": 1}}
    )
    assert (parts["solid"], parts["practiced"], parts["total"]) == (1, 1, 2)
    assert parts["weighted"] == 0.5  # only the checked concept is ready


def test_state_counts_and_the_weeks_wins_keep_practiced_out_of_solid(log):
    from keepfold.dashboard import paths as dash_paths
    from keepfold.planner.daily import _changed_states

    spaced(log, "two-pointers")
    spaced(log, "arrays-basics", source="external")
    states = fold(log.iter_events(), "2026-11-09")[0]
    counts = dash_paths._counts(["two-pointers", "arrays-basics", "ghost"], states)
    assert (counts["solid"], counts["practiced"], counts["not_started"]) == (1, 1, 1)
    won = {c["id"]: c["after"] for c in _changed_states(_Titles(), {}, states, set())}
    assert won == {"two-pointers": "practiced", "arrays-basics": "solid"}


class _Titles:
    entries: dict = {}


def test_lately_and_the_path_line_name_practiced_apart():
    from keepfold.render import _lately

    assert _lately(["A"], [], 0, ["B"]) == ["now solid: A", "now practiced: B"]


def test_the_coming_up_line_names_the_practiced_count_only_when_there_is_one():
    from keepfold.render import _coming_up_line

    base = {"label": "OA", "days": 3, "total": 6, "solid": 1, "more": 0, "forecast": None}
    assert "1 of 6 tested topics solid · 3 practiced" in _coming_up_line({**base, "practiced": 3})
    line = _coming_up_line({**base, "practiced": 0})
    assert "1 of 6 tested topics solid" in line and "practiced" not in line


def test_the_reflect_pack_moved_list_leaves_out_a_model_only_pass(log):
    from keepfold import reflect
    from keepfold.catalog import Catalog

    spaced(log, "two-pointers")  # the model's verdicts alone: Practiced, never "solid"
    spaced(log, "arrays-basics", source="external")  # checked Solid
    now = datetime(2026, 11, 9, 12, tzinfo=UTC)
    moved = reflect.portrait(log.vault, Catalog.load(log.vault), now)["pack"]["moved"]
    assert {m["id"]: m["to"] for m in moved} == {"arrays-basics": "solid"}
