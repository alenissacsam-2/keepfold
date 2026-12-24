"""P1-03 study extras: cards export (CSV, Anki TSV), the morning prep prompt, the dock's clip
box route and the resume evidence map. Made-up vaults only (tests/fixtures/vault_mini)."""

import csv
import io
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _app_helpers import _serve, call
from typer.testing import CliRunner

from keepfold import export_context, prep_prompt, study_cards, webclip
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.planner import evidence
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

FIXTURES = Path(__file__).parent / "fixtures"
CARDS = """
- Why does it work? :: Move the smaller side. [link](http://evil.test/x)
- =SUM(A1) :: starts like a formula
- The {{c1::hash map}} makes lookups fast
"""


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold").mkdir()
    page = r / "concepts" / "two-pointers.md"
    page.write_bytes((page.read_text("utf-8") + CARDS).encode())
    diary = r / "concepts" / "secret-diary.md"
    diary.write_bytes((diary.read_text("utf-8") + "\n- Private? :: Yes\n").encode())
    return r


def test_csv_holds_plain_cards_and_no_private_concept(root):
    text = study_cards.render(study_cards.rows(Vault(root)), "csv")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == ["front", "back", "tags"]
    assert ["Why does it work?", "Move the smaller side. link", "keepfold two-pointers"] in rows
    assert "evil.test" not in text and "Private?" not in text
    assert any(r[0] == "'=SUM(A1)" for r in rows)  # a spreadsheet never runs a card
    assert any(r[0].startswith("The [hash map]") or "[...]" in r[0] for r in rows)


def test_anki_file_has_the_import_header_and_three_tab_columns(root):
    lines = study_cards.render(study_cards.rows(Vault(root)), "anki").splitlines()
    assert lines[:3] == ["#separator:tab", "#html:false", "#tags column:3"]
    assert all(len(ln.split("\t")) == 3 for ln in lines[3:]) and len(lines) > 3


def test_a_concept_with_no_inline_card_exports_its_last_question(root):
    page = root / "concepts" / "arrays-basics.md"
    page.write_bytes((page.read_text("utf-8") + "- A row of items in order.\n").encode())
    EventLog(Vault(root)).append(
        session="cli",
        kind="ask",
        source="external",
        now=datetime.now(UTC),
        fields={"object": "concept:arrays-basics", "question": "What is an array?"},
    )
    got = study_cards.rows(Vault(root))
    assert ("What is an array?", "A row of items in order.", "keepfold arrays-basics") in got


def test_unknown_format_is_refused():
    with pytest.raises(Exception, match="Format must be"):
        study_cards.render([], "pdf")


def test_cli_exports_outside_the_vault_only(root, tmp_path):
    out = tmp_path / "cards.csv"
    ran = CliRunner().invoke(app, ["study", "export-cards", str(out), "--vault", str(root)])
    assert ran.exit_code == 0, ran.output
    assert out.read_text("utf-8").startswith("front,back,tags\n")
    inside = root / "cards.csv"
    bad = CliRunner().invoke(app, ["study", "export-cards", str(inside), "--vault", str(root)])
    assert bad.exit_code != 0 and not inside.exists()


def _future_test(root, days=3):
    day = (datetime.now(UTC) + timedelta(days=days)).date().isoformat()
    page = root / "assessments" / "quiz.md"
    page.write_bytes(
        (
            f'---\nid: "quiz"\ntitle: "Arrays quiz"\ndate: "{day}"\noutcome: "pending"\n'
            'tests: {"concept:two-pointers": 0.6, "concept:arrays-basics": 0.4}\n---\n# Quiz\n'
        ).encode()
    )
    return datetime.fromisoformat(day)


def test_prep_prompt_has_the_card_and_only_act_grade_profile_lines(root):
    day = _future_test(root)
    me = root / "me" / "profile.md"
    me.write_bytes(
        (me.read_text("utf-8") + "\n## Preferences\n- Short answers ^c-aaaa1111\n").encode()
    )
    text = prep_prompt.build(Vault(root), datetime.now(UTC))
    assert "## Today" in text and "## 90-second card" in text
    assert f"{day:%A}'s Arrays quiz" in text and "Two pointers" in text
    assert "Private concept" not in text and "evil.test" not in text
    now = datetime.now(UTC)  # the profile part is export_context's own act-grade snapshot
    snapshot = export_context.build(Vault(root), list(EventLog(Vault(root)).iter_events()), now)
    assert snapshot[0].rstrip() in text


def test_prep_prompt_without_a_test_has_no_card(root):
    assert "90-second" not in prep_prompt.build(Vault(root), datetime.now(UTC))


def test_prep_card_hides_a_private_concept(root):
    page = root / "assessments" / "quiz.md"
    _future_test(root)
    page.write_bytes(page.read_bytes().replace(b"arrays-basics", b"secret-diary"))
    text = prep_prompt.build(Vault(root), datetime.now(UTC))
    assert "Private concept" not in text


@pytest.fixture
def served(root):
    srv, application = _serve(root)
    yield application
    srv.shutdown()
    srv.server_close()


def test_prep_route_answers_the_text(root, served):
    code, got, _, _ = call(served, "GET", "/api/study/prep")
    assert code == 200 and "## Today" in got["text"]


def test_clip_route_runs_the_clip_path_once_with_the_pasted_url(served, monkeypatch):
    seen = []

    def clip(vault, urls, **kw):
        seen.append((list(urls), kw))
        return {"imported": 1, "duplicate": 0, "read": 1}

    monkeypatch.setattr(webclip, "clip", clip)
    monkeypatch.setattr(webclip, "report_line", lambda r: "Clipped 1 page")
    code, got, _, _ = call(served, "POST", "/api/study/clip", {"url": " https://a.example/p "})
    assert code == 200 and got == {"said": "Clipped 1 page"}
    assert seen == [(["https://a.example/p"], {})]


@pytest.mark.parametrize(
    "body", [{"url": "ftp://x"}, {"url": "not a link"}, {"url": "https://a.b", "x": 1}, {}]
)
def test_clip_route_refuses_anything_but_one_web_address(served, monkeypatch, body):
    monkeypatch.setattr(webclip, "clip", lambda *a, **k: pytest.fail("fetched"))
    assert call(served, "POST", "/api/study/clip", body)[0] == 400


def test_clip_route_reports_a_page_that_could_not_be_saved(served, monkeypatch):
    monkeypatch.setattr(
        webclip, "clip", lambda v, u, **k: {"imported": 0, "duplicate": 0, "read": 0}
    )
    monkeypatch.setattr(webclip, "report_line", lambda r: "Could not read it")
    code, got, _, _ = call(served, "POST", "/api/study/clip", {"url": "https://a.example/p"})
    assert code == 400 and "Could not read it" in str(got)


def test_evidence_map_shows_proof_and_what_is_missing(root):
    (root / "projects").mkdir()
    (root / "projects" / "tracker.md").write_bytes(
        b'---\nid: "tracker"\n---\n# Tracker\n\nUses [[arrays-basics]].\n'
    )
    prob = root / "problems" / "lc-1.md"
    prob.write_bytes(prob.read_bytes().replace(b"attempted", b"solved"))
    (root / "problems" / "lc-167.md").write_bytes(
        b'---\nid: "lc-167"\nconcepts: ["[[secret-diary]]"]\nstatus: "solved"\n---\n# x\n'
    )
    v = Vault(root)
    (role,) = evidence.fold(v, Catalog.load(v))
    assert role["title"] == "Graduate engineer at Acme"
    by = {c["id"]: c for c in role["concepts"]}
    assert by["arrays-basics"]["projects"] == ["tracker"] and by["arrays-basics"]["problems"] == [
        "lc-1"
    ]
    assert by["two-pointers"]["projects"] == [] and by["two-pointers"]["problems"] == ["lc-1"]
    assert "secret-diary" not in by and role["missing"] == []


def test_evidence_map_lists_a_concept_nothing_proves(root):
    v = Vault(root)
    (role,) = evidence.fold(v, Catalog.load(v))
    assert set(role["missing"]) == {"arrays-basics", "two-pointers"}


def test_evidence_cli_prints_the_missing_concepts(root):
    ran = CliRunner().invoke(app, ["study", "evidence", "--vault", str(root)])
    assert ran.exit_code == 0, ran.output
    assert "Graduate engineer at Acme" in ran.output and "missing" in ran.output
