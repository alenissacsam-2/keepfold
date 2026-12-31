"""The Study tab's unsure list over HTTP: GET and POST /api/study/unsure. A click writes one
`unsure` event through keepfold_log's own code path (the server stamps it, the body names only the
concept, the reason, the action and a plan); Undo and Remove are the same call with
`action: remove`; the list is the fold, so a checked pass after the mark clears it and nothing moves
a level. Made-up vaults only (tests/fixtures/vault_mini)."""

import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from _app_helpers import _serve, call

from keepfold import levels
from keepfold.events import EventLog
from keepfold.levels import APP_CLIENT
from keepfold.planner import unsure
from keepfold.vault import Vault

URL = "/api/study/unsure"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir(exist_ok=True)
    return r


@pytest.fixture
def served(root):
    srv, app = _serve(root)
    yield app
    srv.shutdown()
    srv.server_close()


def ids(root):
    """The unsure events (a refused call may still open and close its own session)."""
    return {e["id"] for e in EventLog(Vault(root)).iter_events() if unsure.is_mark(e)}


def listed(served):
    return call(served, "GET", URL)[1]["items"]


def test_an_empty_list_to_start_with(served):
    assert call(served, "GET", URL)[:2] == (200, {"items": []})


def test_the_button_adds_a_concept_and_the_list_shows_it_as_plain_text(root, served):
    before = ids(root)
    code, out, _, _ = call(served, "POST", URL, {"concept": "two-pointers", "reason": "skipped"})
    assert code == 200
    (item,) = out["items"]
    assert (item["concept"], item["title"], item["reason"]) == (
        "two-pointers",
        "Two pointers",
        "skipped",
    )
    assert listed(served) == out["items"]
    (ev,) = [e for e in EventLog(Vault(root)).iter_events() if unsure.is_mark(e)]
    assert ev["id"] not in before and ev["payload"]["reason"] == "skipped"
    assert ev["grader"]["client"] == APP_CLIENT and {"id", "ts", "day", "source"} <= set(ev)


def test_remove_takes_it_off_and_so_does_undo_after_a_second_mark(served):
    call(served, "POST", URL, {"concept": "two-pointers"})
    call(served, "POST", URL, {"concept": "arrays-basics", "reason": "skipped"})
    assert [i["concept"] for i in listed(served)] == ["arrays-basics", "two-pointers"]
    code, out, _, _ = call(served, "POST", URL, {"concept": "two-pointers", "action": "remove"})
    assert code == 200 and [i["concept"] for i in out["items"]] == ["arrays-basics"]


def test_a_checked_pass_after_the_mark_clears_it_and_a_model_pass_does_not(root, served):
    call(served, "POST", URL, {"concept": "two-pointers"})
    call(served, "POST", URL, {"concept": "arrays-basics"})
    log = EventLog(Vault(root))
    for concept, grader in (
        ("two-pointers", {"client": APP_CLIENT, "model": "self"}),
        ("arrays-basics", {"client": "claude-desktop", "model": "m"}),
    ):
        log.append(
            session="cli",
            kind="grade",
            source="tutor",
            grader=grader,
            now=datetime.now(UTC),
            fields={"object": f"concept:{concept}", "verdict": "correct", "question": "q"},
        )
    assert [i["concept"] for i in listed(served)] == ["arrays-basics"]


def test_a_mark_moves_no_level(root, served):
    before = levels.replay(Vault(root), today="2026-12-22")
    call(served, "POST", URL, {"concept": "two-pointers", "reason": "skipped"})
    assert levels.replay(Vault(root), today="2026-12-22") == before


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"reason": "skipped"},
        {"concept": 7},
        {"concept": "two-pointers", "reason": "bored"},
        {"concept": "two-pointers", "action": "toggle"},
        {"concept": "two-pointers", "ts": "1999-01-01"},
        {"concept": "two-pointers", "source": "external", "grader": {"client": "x"}},
        {"concept": "two-pointers", "track": "no-such-plan"},
    ],
)
def test_a_bad_or_forged_body_is_refused_and_writes_nothing(root, served, body):
    before = ids(root)
    assert call(served, "POST", URL, body)[0] == 400
    assert ids(root) == before


def test_a_concept_the_app_does_not_show_is_a_404(root, served):
    before = ids(root)
    for concept in ("no-such-concept", "secret-diary"):  # unknown, private
        assert call(served, "POST", URL, {"concept": concept})[0] == 404, concept
    assert ids(root) == before


def test_a_private_concept_marked_elsewhere_is_never_listed(root, served):
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="tutor",
        now=datetime.now(UTC),
        fields={
            "object": "concept:secret-diary",
            "payload": {"kind": "unsure", "action": "add", "reason": "unsure"},
        },
    )
    assert listed(served) == []


def test_it_needs_the_apps_key(served):
    assert call(served, "GET", URL, token=False)[0] in (401, 403)
    assert call(served, "POST", URL, {"concept": "two-pointers"}, token=False)[0] in (401, 403)
