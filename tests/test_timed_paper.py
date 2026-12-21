"""Timed OA practice (planner.practice sections, POST /api/study/mock, the per-section trend on
the placement path's dashboard row). Made-up vaults only (tests/fixtures/vault_mini)."""

import shutil
from pathlib import Path

import pytest
from _app_helpers import _serve, call

from keepfold import planner
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

FIXTURES = Path(__file__).parent / "fixtures"
URL = "/api/study/mock"
ROW = {"correct": 12, "total": 15, "seconds": 900}


def _ev(day, sections, *, kind="mock", ev_id="e1"):
    payload = {"kind": "assessment_result", "assessment_kind": kind, "sections": sections}
    return {"id": ev_id, "kind": "log", "day": day, "payload": payload}


# ---- the budget and the checked result ----------------------------------------------------


def test_the_paper_has_four_sections_with_a_budget_each():
    assert planner.timed_sections() == [
        {"id": "quant", "minutes": 20},
        {"id": "logical", "minutes": 15},
        {"id": "verbal", "minutes": 15},
        {"id": "coding", "minutes": 30},
    ]


def test_a_result_is_checked_and_scored_as_typed_marks():
    ok = planner.check_sections(
        {"quant": ROW, "coding": {"correct": 1, "total": 2, "seconds": 1800}}
    )
    assert ok["quant"] == ROW and planner.sections_score(ok) == "13/17"
    assert planner.check_sections(None) is None


@pytest.mark.parametrize(
    "bad",
    [
        {},
        [],
        {"maths": ROW},
        {"quant": {**ROW, "extra": 1}},
        {"quant": {"correct": 1, "total": 2}},
        {"quant": {**ROW, "correct": 16}},
        {"quant": {**ROW, "correct": -1}},
        {"quant": {**ROW, "total": 0}},
        {"quant": {**ROW, "total": 501}},
        {"quant": {**ROW, "seconds": 1201}},  # quant has 20 minutes
        {"quant": {**ROW, "seconds": -1}},
        {"quant": {**ROW, "correct": 1.5}},
        {"quant": {**ROW, "correct": True}},
        {"quant": {**ROW, "seconds": "900"}},
        {"quant": "12/15"},
    ],
)
def test_a_bad_section_result_is_refused(bad):
    with pytest.raises(VaultError):
        planner.check_sections(bad)


# ---- the trend fold -----------------------------------------------------------------------


def test_the_trend_is_a_fold_of_mock_sittings_per_section_oldest_first():
    events = [
        _ev("2026-12-01", {"quant": ROW}, ev_id="a"),
        _ev("2026-12-02", {"quant": {**ROW, "correct": 9}, "verbal": ROW}, ev_id="b"),
        _ev("2026-12-03", {"quant": ROW}, kind="oa", ev_id="c"),  # not a mock
        _ev("2026-12-04", {"quant": ROW}, ev_id="d"),
        {"id": "v", "kind": "void", "ref": "d", "day": "2026-12-05"},  # voided
        _ev("2026-12-05", {"maths": ROW}, ev_id="f"),  # a hand-edited line
        {"id": "g", "kind": "log", "day": "2026-12-06", "payload": {"kind": "assessment_result"}},
    ]
    trend = planner.section_trend(events)
    assert [r["day"] for r in trend["quant"]] == ["2026-12-01", "2026-12-02"]
    assert trend["quant"][1]["correct"] == 9 and list(trend["verbal"]) == [
        {"day": "2026-12-02", **ROW}
    ]
    assert set(trend) == {"quant", "verbal"}


def test_the_trend_keeps_the_last_sittings():
    events = [_ev(f"2026-12-{d:02d}", {"quant": ROW}, ev_id=str(d)) for d in range(1, 13)]
    days = [r["day"] for r in planner.section_trend(events)["quant"]]
    assert len(days) == planner.practice.TREND_KEEP and days[-1] == "2026-12-12"


# ---- the route ----------------------------------------------------------------------------


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    return r


@pytest.fixture
def served(root):
    srv, app = _serve(root)
    yield app
    srv.shutdown()
    srv.server_close()


def _mocks(root):
    return [n for n in Vault(root).iter_notes("assessment") if n.id.startswith("mock-")]


def test_a_result_is_logged_as_a_mock_assessment_and_shows_in_the_trend(root, served):
    body = {"sections": {"quant": ROW, "logical": {"correct": 5, "total": 10, "seconds": 600}}}
    code, out, _, _ = call(served, "POST", URL, body)
    assert code == 200
    (note,) = _mocks(root)
    assert note.id == out["id"]
    assert (note.fields["outcome"], note.fields["score"]) == ("taken", "17/25")
    ev = next(
        e
        for e in EventLog(Vault(root)).iter_events()
        if (e.get("payload") or {}).get("assessment") == out["id"]
    )
    assert (
        ev["payload"]["assessment_kind"] == "mock" and ev["payload"]["sections"] == body["sections"]
    )
    assert ev["source"] != "external" and ev["grader"]["client"]  # server-stamped
    call(served, "POST", "/api/study/path", {"title": "Drives", "kind": "placement"})
    row = {p["id"]: p for p in call(served, "GET", "/api/home")[1]["paths"]}["placement"]
    assert [s["id"] for s in row["mock"]["sections"]] == ["quant", "logical", "verbal", "coding"]
    assert row["mock"]["trend"]["quant"][0]["correct"] == 12


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"sections": {}},
        {"sections": {"maths": ROW}},
        {"sections": {"quant": {**ROW, "correct": 99}}},
        {"sections": {"quant": {**ROW, "seconds": 5000}}},
        {"sections": {"quant": ROW}, "id": "forged"},
        {"sections": {"quant": ROW}, "score": "100/100"},
        {"sections": {"quant": ROW}, "ts": "2020-01-01T00:00:00Z"},
        {"sections": [ROW]},
        {"sections": None},
    ],
)
def test_a_bad_body_is_a_400_and_writes_nothing(root, served, body):
    assert call(served, "POST", URL, body)[0] == 400
    assert not _mocks(root)


def test_the_key_and_the_origin_are_checked_as_everywhere(root, served):
    body = {"sections": {"quant": ROW}}
    assert call(served, "POST", URL, body, token=False)[0] == 401
    assert call(served, "POST", URL, body, origin="http://evil.test")[0] == 403
    assert not _mocks(root)
