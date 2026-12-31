"""The Study page's in-app review: GET /api/study/review (the cards) and POST /api/study/review
(one self-rated card, written as a `grade` event through keepfold_grade's own path). Made-up
vaults only (tests/fixtures/vault_mini)."""

import http.client
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _app_helpers import _serve, call

from keepfold.events import EventLog
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
LONG_AGO = timedelta(days=9)
HOSTILE = "Why [two pointers](http://evil.test/x) work? ![x](http://evil.test/p.png) <b>now</b>"


def _refused_length_alone(app, body: dict) -> int:
    """The status of a POST whose declared length is over the cap. Only the headers are
    sent: the server refuses on the length and closes without reading the body, and a
    client still sending that body gets a reset (macOS CI), so the body is not sent."""
    data = json.dumps(body).encode()
    c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=30)
    c.putrequest("POST", "/api/study/review", skip_host=True)
    c.putheader("Host", f"127.0.0.1:{app.port}")
    c.putheader("X-Keepfold-Token", app.token)
    c.putheader("Content-Type", "application/json")
    c.putheader("Content-Length", str(len(data)))
    c.endheaders()
    r = c.getresponse()
    r.read()
    c.close()
    return r.status


def _event(log: EventLog, kind: str, concept: str, ago: timedelta, **fields) -> None:
    log.append(
        session="cli",
        kind=kind,
        source="external",
        now=datetime.now(UTC) - ago,
        fields={"object": f"concept:{concept}", "item_type": "recall", **fields},
    )


@pytest.fixture
def root(tmp_path):
    """Three concepts graded wrong long ago (so all are due): two-pointers asked twice (the
    later question wins; no answer key), arrays-basics never asked, secret-diary (private) asked."""
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    log = EventLog(Vault(r))
    _event(log, "ask", "two-pointers", LONG_AGO + timedelta(days=1), question="An older question?")
    _event(log, "ask", "two-pointers", LONG_AGO + timedelta(hours=1), question=HOSTILE)
    _event(log, "ask", "secret-diary", LONG_AGO, question="What is in the diary?")
    for c in ("two-pointers", "arrays-basics", "secret-diary"):
        _event(log, "grade", c, LONG_AGO, verdict="wrong")
    return r


@pytest.fixture
def served(root):
    srv, app = _serve(root)
    yield app
    srv.shutdown()
    srv.server_close()


def _ids(root: Path) -> set[str]:
    return {e["id"] for e in EventLog(Vault(root)).iter_events()}


def test_the_queue_holds_only_due_asked_public_concepts_with_plain_text(served):
    code, got, _, _ = call(served, "GET", "/api/study/review")
    assert code == 200 and got["due"] == 1
    (card,) = got["cards"]  # arrays-basics was never asked; secret-diary is private
    assert card["id"] == "two-pointers" and card["title"] == "Two pointers"
    assert card["question"] == "Why two pointers work? now"  # the latest ask, links and images gone
    assert card["answer"].startswith("Move the pointer on the smaller side.")  # the page's lines


def test_an_answer_key_is_the_answer_when_the_ask_has_one(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    log = EventLog(Vault(r))
    _event(log, "ask", "two-pointers", LONG_AGO, question="Q?", answer_key="Move the smaller side")
    _event(log, "grade", "two-pointers", LONG_AGO, verdict="wrong")
    srv, app = _serve(r)
    try:
        cards = call(app, "GET", "/api/study/review")[1]["cards"]
    finally:
        srv.shutdown()
        srv.server_close()
    assert [(c["question"], c["answer"]) for c in cards] == [("Q?", "Move the smaller side")]


@pytest.mark.parametrize(
    ("rating", "verdict", "confidence", "said"),
    [
        (1, "wrong", None, "Again"),
        (2, "correct", 2, "Hard"),
        (3, "correct", 3, "Good"),
        (4, "correct", 4, "Easy"),
    ],
)
def test_a_rating_writes_one_grade_with_server_stamped_fields(
    root, served, rating, verdict, confidence, said
):
    before = _ids(root)
    code, out, _, _ = call(
        served, "POST", "/api/study/review", {"id": "two-pointers", "rating": rating}
    )
    assert code == 200 and out["recorded"] is True and out["due"] == 0
    new = [e for e in EventLog(Vault(root)).iter_events() if e["id"] not in before]
    grades = [e for e in new if e["kind"] == "grade"]
    assert len(grades) == 1 and {e["kind"] for e in new} <= {"grade", "open", "close"}
    g = grades[0]
    assert (g["object"], g["verdict"], g.get("confidence"), g["learner_answer"]) == (
        "concept:two-pointers",
        verdict,
        confidence,
        said,
    )
    assert g["question"] == HOSTILE  # the past ask's own words, read by the server
    assert g["grader"] == {"client": "keepfold-app", "model": "self"}
    assert {"id", "ts", "day", "predicted_p", "source"} <= set(g)
    got = call(served, "GET", "/api/study/review")[1]["cards"]
    assert got == []  # graded today: not due again
    assert not [n.id for n in Vault(root).iter_notes("session")]  # no "Chat with an AI app" page


def test_forged_fields_are_refused_and_write_nothing(root, served):
    before = _ids(root)
    forged = {"id": "two-pointers", "rating": 3}
    for extra in (
        {"ts": "2020-01-01T00:00:00Z"},
        {"source": "external"},
        {"grader": {"client": "mcp"}},
        {"predicted_p": 0.9},
        {"question": "Mine?"},
        {"verdict": "correct"},
    ):
        assert call(served, "POST", "/api/study/review", {**forged, **extra})[0] == 400, extra
    assert call(served, "POST", "/api/study/review", {"id": "two-pointers"})[0] == 400
    assert _ids(root) == before


@pytest.mark.parametrize("rating", [0, 5, -1, "3", True, 2.0, None])
def test_a_bad_rating_is_a_400(root, served, rating):
    before = _ids(root)
    assert (
        call(served, "POST", "/api/study/review", {"id": "two-pointers", "rating": rating})[0]
        == 400
    )
    assert _ids(root) == before


@pytest.mark.parametrize("cid", ["secret-diary", "arrays-basics", "nope", "dsa", "", None, 7])
def test_a_concept_the_review_would_not_offer_is_refused(root, served, cid):
    """private; due but never asked; unknown; a domain, not a concept; not an id at all"""
    before = _ids(root)
    code = call(served, "POST", "/api/study/review", {"id": cid, "rating": 3})[0]
    assert code in (400, 404) and (code == 404 or not isinstance(cid, str))
    assert _ids(root) == before


def test_a_second_grade_of_the_same_card_is_refused(root, served):
    assert call(served, "POST", "/api/study/review", {"id": "two-pointers", "rating": 4})[0] == 200
    before = _ids(root)
    assert call(served, "POST", "/api/study/review", {"id": "two-pointers", "rating": 4})[0] == 404
    assert _ids(root) == before


def test_the_key_the_origin_and_the_size_are_checked_as_everywhere(root, served):
    body = {"id": "two-pointers", "rating": 3}
    before = _ids(root)
    assert call(served, "GET", "/api/study/review", token=False)[0] == 401
    assert call(served, "POST", "/api/study/review", body, token=False)[0] == 401
    assert call(served, "POST", "/api/study/review", body, token="wrong")[0] == 401
    assert call(served, "POST", "/api/study/review", body, origin="http://evil.test")[0] == 403
    assert _refused_length_alone(served, {**body, "pad": "x" * 70_000}) == 413
    assert call(served, "POST", "/api/study/review", body, ctype="text/plain")[0] == 415
    assert _ids(root) == before
