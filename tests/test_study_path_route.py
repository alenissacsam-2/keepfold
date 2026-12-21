"""POST /api/study/path: the Study page's form that starts a learning path. It writes a `track`
through keepfold_add's own code path (`_ambient_call`); the body names only a title, a kind and an
optional goal day. Made-up vaults only (tests/fixtures/vault_mini)."""

import shutil
from pathlib import Path

import pytest
from _app_helpers import _serve, call

from keepfold.events import EventLog
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
URL = "/api/study/path"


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


def _tracks(root: Path) -> set[str]:
    return {n.id for n in Vault(root).iter_notes("track")}


def _paths(app) -> dict:
    return {p["id"]: p for p in call(app, "GET", "/api/home")[1]["paths"]}


@pytest.mark.parametrize(
    ("kind", "title", "key"),
    [
        ("placement", "Campus drives", "placement"),
        ("coursework", "Semester 5", "coursework"),
        ("plan", "  Learn Rust  ", "learn-rust"),
        ("plan", "Placement", "placement-plan"),
    ],
)
def test_a_track_is_made_under_the_path_and_the_dashboard_lists_it(root, served, kind, title, key):
    before = _tracks(root)
    code, out, _, _ = call(
        served, "POST", URL, {"title": title, "kind": kind, "deadline": "2031-05-04"}
    )
    assert code == 200 and out["path"] == key and out["id"] in _tracks(root) - before
    note = next(n for n in Vault(root).iter_notes("track") if n.id == out["id"])
    assert (note.fields["path"], note.fields["status"], str(note.fields["deadline"])) == (
        key,
        "active",
        "2031-05-04",
    )
    row = _paths(served)[key]
    assert row["kind"] == (kind if kind != "plan" else "plan") and row["deadline"] == "2031-05-04"
    grader = [e for e in EventLog(Vault(root)).iter_events() if e["kind"] == "open"]
    assert grader  # written in a session of its own, as every click is


def test_the_deadline_is_optional(root, served):
    code, out, _, _ = call(served, "POST", URL, {"title": "Quant", "kind": "plan"})
    assert code == 200
    note = next(n for n in Vault(root).iter_notes("track") if n.id == out["id"])
    assert "deadline" not in note.fields


@pytest.mark.parametrize(
    "body",
    [
        {"title": "X", "kind": "plan", "id": "forged"},
        {"title": "X", "kind": "plan", "ts": "2020-01-01T00:00:00Z"},
        {"title": "X", "kind": "plan", "source": "external"},
        {"title": "X", "kind": "plan", "path": "placement"},
        {"title": "X", "kind": "plan", "fields": {"status": "done"}},
        {"title": "X"},
        {"kind": "plan"},
        {"title": "X", "kind": "syllabus"},
        {"title": "X", "kind": None},
        {"title": "X", "kind": "plan", "deadline": "2031-02-30"},
        {"title": "X", "kind": "plan", "deadline": "next week"},
        {"title": "X", "kind": "plan", "deadline": "20310504"},
        {"title": "X", "kind": "plan", "deadline": 5},
        {"title": "", "kind": "plan"},
        {"title": "   ", "kind": "plan"},
        {"title": 7, "kind": "plan"},
        {"title": "x" * 121, "kind": "plan"},
        {"title": "two\nlines", "kind": "plan"},
        {"title": "two\rlines", "kind": "plan"},
    ],
)
def test_a_bad_body_is_a_400_and_writes_nothing(root, served, body):
    before = _tracks(root)
    assert call(served, "POST", URL, body)[0] == 400
    assert _tracks(root) == before


def test_the_longest_title_is_accepted(root, served):
    assert call(served, "POST", URL, {"title": "x" * 120, "kind": "plan"})[0] == 200


def test_the_key_and_the_origin_are_checked_as_everywhere(root, served):
    body = {"title": "Quant", "kind": "plan"}
    before = _tracks(root)
    assert call(served, "POST", URL, body, token=False)[0] == 401
    assert call(served, "POST", URL, body, token="wrong")[0] == 401
    assert call(served, "POST", URL, body, origin="http://evil.test")[0] == 403
    assert _tracks(root) == before
