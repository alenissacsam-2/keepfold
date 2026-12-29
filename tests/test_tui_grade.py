"""The shell's grading path: `study_review.grade_kwargs` + `tools.owner_call.call_as_owner`, the
very code the app's Review route runs. A fixture vault only; conftest points ~/.keepfold at tmp."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from keepfold import study_review
from keepfold.events import EventLog
from keepfold.levels import APP_CLIENT
from keepfold.levels.items import _items
from keepfold.tools.owner_call import call_as_owner
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
LONG_AGO = timedelta(days=9)
KEY = "Move the pointer on the smaller side"


def _event(log: EventLog, kind: str, concept: str, **fields) -> None:
    log.append(
        session="cli",
        kind=kind,
        source="external",
        now=datetime.now(UTC) - LONG_AGO,
        fields={"object": f"concept:{concept}", "item_type": "recall", **fields},
    )


@pytest.fixture
def root(tmp_path):
    """two-pointers asked with an answer key and graded wrong long ago, so it is due."""
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    log = EventLog(Vault(r))
    _event(log, "ask", "two-pointers", question="Which side moves?", answer_key=KEY)
    _event(log, "grade", "two-pointers", question="Which side moves?", verdict="wrong")
    return r


def _ids(root: Path) -> set[str]:
    return {e["id"] for e in EventLog(Vault(root)).iter_events()}


def _new_grade(root: Path, before: set[str]) -> dict:
    new = [e for e in EventLog(Vault(root)).iter_events() if e["id"] not in before]
    (g,) = [e for e in new if e["kind"] == "grade"]
    return g


def _verdicts(root: Path):
    return [i for i in _items(list(EventLog(Vault(root)).iter_events()), None) if i.verdict]


def _ask_id(root: Path) -> str:
    return next(e["id"] for e in EventLog(Vault(root)).iter_events() if e["kind"] == "ask")


def test_grade_through_call_as_owner_writes_the_apps_event_shape(root):
    now = datetime.now(UTC)
    kwargs = study_review.grade_kwargs(Vault(root), "two-pointers", 3, now)
    assert kwargs == {
        "concept": "two-pointers",
        "question": "Which side moves?",
        "item_type": "recall",
        "learner_answer": "Good",
        "verdict": "correct",
        "confidence": 3,
    }
    before, holder = _ids(root), SimpleNamespace(core=None)
    call_as_owner(holder, root, "keepfold_grade", kwargs, "Review in the keepfold shell")
    g = _new_grade(root, before)
    assert g["grader"] == {"client": APP_CLIENT, "model": "self"}
    assert {"id", "ts", "day", "predicted_p", "source"} <= set(g)
    assert holder.core[0] == root and holder.core[1].app_clicks is True
    assert study_review.grade_kwargs(Vault(root), "two-pointers", 3, now) is None  # not due again


def test_a_rating_of_again_is_wrong_with_no_confidence(root):
    kwargs = study_review.grade_kwargs(Vault(root), "two-pointers", 1, datetime.now(UTC))
    assert kwargs["verdict"] == "wrong" and "confidence" not in kwargs


def test_stamped_fields_are_not_taken_from_input(root):
    kwargs = study_review.grade_kwargs(Vault(root), "two-pointers", 4, datetime.now(UTC))
    before = _ids(root)
    forged = {**kwargs, "grader": {"client": "evil"}, "source": "x", "id": "y", "ts": "z"}
    with pytest.raises(TypeError):  # the tool takes no such argument: nothing is written
        call_as_owner(SimpleNamespace(core=None), root, "keepfold_grade", forged, "s")
    assert not [
        e
        for e in EventLog(Vault(root)).iter_events()
        if e["id"] not in before and e["kind"] == "grade"
    ]


def test_the_shell_passes_its_own_client_id_only_through_the_parameter(root):
    kwargs = study_review.grade_kwargs(Vault(root), "two-pointers", 3, datetime.now(UTC))
    before = _ids(root)
    call_as_owner(SimpleNamespace(core=None), root, "keepfold_grade", kwargs, "s", client="shell-x")
    assert _new_grade(root, before)["grader"]["client"] == "shell-x"


def test_a_key_mismatch_is_partial_for_a_model_but_the_owners_click_is_checked(root):
    ask = _ask_id(root)
    answer = {"learner_answer": "Move the bigger side", "verdict": "correct"}
    # a model's own pass the ask's answer_key does not match: partial, not verified
    EventLog(Vault(root)).append(
        session="cli",
        kind="grade",
        source="tutor",
        grader={"client": "claude-desktop", "model": "m"},
        now=datetime.now(UTC),
        fields={"object": "concept:two-pointers", "ref": ask, "item_type": "recall", **answer},
    )
    assert (_verdicts(root)[-1].verdict, _verdicts(root)[-1].verified) == ("partial", False)
    # the same answer settled by the owner's click through call_as_owner: a checked pass
    _event(EventLog(Vault(root)), "ask", "two-pointers", question="Again?", answer_key=KEY)
    ask2 = [e["id"] for e in EventLog(Vault(root)).iter_events() if e["kind"] == "ask"][-1]
    call_as_owner(
        SimpleNamespace(core=None), root, "keepfold_grade", {"item_id": ask2, **answer}, "s"
    )
    assert (_verdicts(root)[-1].verdict, _verdicts(root)[-1].verified) == ("correct", True)


@pytest.mark.parametrize("cid", ["nope", "secret-diary", "arrays-basics", "pyq:missing"])
def test_a_card_not_offered_now_is_none(root, cid):
    assert study_review.grade_kwargs(Vault(root), cid, 3, datetime.now(UTC)) is None


@pytest.mark.parametrize("rating", [0, 5, 7])
def test_a_bad_rating_is_a_value_error(root, rating):
    with pytest.raises(ValueError):
        study_review.grade_kwargs(Vault(root), "two-pointers", rating, datetime.now(UTC))


def test_a_refused_call_is_a_value_error_and_leaves_no_open_session(root):
    holder = SimpleNamespace(core=None)
    with pytest.raises(ValueError):
        call_as_owner(holder, root, "keepfold_grade", {"concept": "two-pointers"}, "s")
    assert holder.core[1].sessions.current is None
