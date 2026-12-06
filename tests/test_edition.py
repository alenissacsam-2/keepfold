"""W3 (PLAN §10, TEAM-SERVER-DESIGN C3): the edition switch. `edition: student | personal |
business` in config.yaml, unset reads as student (today's app); Personal and Business turn the
study layer off, get their own Home and no study tools in tools/list; switching never touches a
note or an event; the first run asks once, mapped from the picks; the Business screen offers its
three choices and installs nothing. Made-up vaults and fake homes only."""

import hashlib
import json
from pathlib import Path

import pytest
from test_app import _serve, call
from test_home_layout import _quiet
from test_mcp_split import tools_list

from keepfold import flags, intent, taint
from keepfold.app import actions, server
from keepfold.app.routes import setup as setup_routes
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

STUDY_TOOLS = {"keepfold_start", "keepfold_ask", "keepfold_grade", "keepfold_end"}


@pytest.fixture
def study(root_committed):
    """vault_mini (concepts, tracks, an assessment: someone who studies) with the app's folder."""
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    return root_committed


def _tree(root: Path) -> dict:
    """Every note and event under the vault (not the app's own caches or git), as hashes."""
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()
            and p.relative_to(root).parts[0] not in (".git", ".keepfold")}


def _names(root) -> set[str]:
    return {t["name"] for t in json.loads(tools_list(root))["tools"]}


def test_unset_or_odd_edition_reads_student():
    assert flags.edition() == "student"
    for odd in ("pro", 3, None, ["personal"]):
        taint.write_config({"edition": odd})
        assert flags.edition() == "student"


def test_set_edition_stores_one_of_three_and_refuses_the_rest():
    for e in flags.EDITIONS:
        assert flags.set_edition(e) == e and flags.edition() == e
    with pytest.raises(ValueError):
        flags.set_edition("enterprise")
    with pytest.raises(ValueError):
        flags.set_edition(["personal"])
    assert flags.edition() == "business"


def test_a_vault_with_study_data_defaults_to_student_and_keeps_it(study, monkeypatch):
    _quiet(monkeypatch)
    srv, app = _serve(study)
    try:
        home = call(app, "GET", "/api/home")[1]
        assert home["edition"] == "student" and home["studies"] is True
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("edition", ["personal", "business"])
def test_switching_turns_study_off_and_back_and_never_touches_the_notes(
        study, monkeypatch, edition):
    _quiet(monkeypatch)
    before = _tree(study)
    srv, app = _serve(study)
    try:
        assert call(app, "GET", "/api/home")[1]["studies"] is True
        assert call(app, "POST", "/api/about/edition", {"edition": edition})[1] == {
            "edition": edition}
        assert call(app, "GET", "/api/about")[1]["edition"] == edition
        home = call(app, "GET", "/api/home")[1]
        assert home["edition"] == edition and home["studies"] is False
        assert home["leeches"] == []  # the Study tab's own data is off too
        assert _tree(study) == before  # not a note, not an event
        call(app, "POST", "/api/about/edition", {"edition": "student"})
        home = call(app, "GET", "/api/home")[1]
        assert home["edition"] == "student" and home["studies"] is True
        assert _tree(study) == before
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_picks_never_turn_study_on_in_personal(study, monkeypatch):
    _quiet(monkeypatch)
    intent.save(Vault(study), ["student"])
    srv, app = _serve(study)
    try:
        call(app, "POST", "/api/about/edition", {"edition": "personal"})
        assert call(app, "GET", "/api/home")[1]["studies"] is False
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("body", [{}, {"edition": "pro"}, {"edition": ["student"]},
                                  {"edition": "student", "x": 1}, {"edition": None}])
def test_the_edition_route_takes_one_known_edition(study, monkeypatch, body):
    _quiet(monkeypatch)
    srv, app = _serve(study)
    try:
        assert call(app, "POST", "/api/about/edition", body)[0] == 400
        assert call(app, "POST", "/api/about/edition", {"edition": "personal"},
                    token=False)[0] in (401, 403)
        assert flags.edition() == "student"
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_study_tools_are_listed_for_student_only(study):
    assert STUDY_TOOLS <= _names(study)  # student: today's list (test_mcp_split)
    full = _names(study)
    for edition in ("personal", "business"):
        flags.set_edition(edition)
        got = _names(study)
        assert got == full - STUDY_TOOLS and "keepfold_prime" in got and "keepfold_recall" in got
    flags.set_edition("student")
    assert _names(study) == full


def test_mcp_tools_five_in_personal_lists_no_study_tool(study):
    taint.write_config({"mcp": {"tools": "five"}})
    flags.set_edition("personal")
    assert not STUDY_TOOLS & _names(study)


def test_the_first_run_maps_the_picks_to_a_suggestion(study):
    assert intent.edition_for([]) is None
    assert intent.edition_for(["student"]) == intent.edition_for(["learning", "goals"]) == "student"
    assert intent.edition_for(["working"]) == intent.edition_for(["remember", "research"]) \
        == "personal"
    app = server.App(study)
    st = app.setup()["edition"]
    assert st == {"value": "student", "suggest": None, "asked": False}
    app.setup_intent({"picks": ["working"], "answers": {}})
    st = app.setup()["edition"]  # picks saved, edition not asked: still today's app
    assert st == {"value": "student", "suggest": "personal", "asked": False}
    assert flags.edition() == "student"


def test_the_first_runs_answer_is_stored_once_and_is_config_only(study):
    before = _tree(study)
    app = server.App(study)
    out = app.setup_intent({"picks": ["working"], "answers": {}, "edition": "business"})
    assert out == {"picks": ["working"], "saved": 0}
    assert app.setup()["edition"] == {"value": "business", "suggest": "personal", "asked": True}
    assert _tree(study) == before
    with pytest.raises(ValueError):  # refused: nothing written, the answer stays
        app.setup_intent({"picks": ["goals"], "answers": {}, "edition": "pro"})
    assert flags.edition() == "business" and intent.load(Vault(study)) == ["working"]


def test_the_wizard_asks_the_question_and_sends_the_pick():
    js = (server.ASSETS / "app.js").read_text(encoding="utf-8")
    assert "'What will you use Keepfold for?'" in js
    for label in ("Studying", "My own life and work", "My team or company"):
        assert f"'{label}'" in js
    assert "edition: ed" in js and "/api/about/edition" in js


# ---- the Business screen ----------------------------------------------------------------------

@pytest.fixture
def biz(study, monkeypatch):
    """An app with a fake business package (`pkg` says what it carries) and no real process."""
    _quiet(monkeypatch)
    pkg = {"installed": True, "join": False}
    monkeypatch.setattr(setup_routes, "business_package", lambda: dict(pkg))
    ran = []
    stdin = []  # what each run_proc call was given on its standard input
    monkeypatch.setattr(actions, "run_proc", lambda job, args, env=None, input=None: (
        ran.append(args), stdin.append(input), job.say("running: " + " ".join(args)),
        {"ok": True, "lines": ["Team root: x", "https://h:8443/auth/bootstrap#C"]})[-1])
    monkeypatch.setattr(actions, "_popen", lambda *a, **k: ran.append(("popen", *a)))
    flags.set_edition("business")
    srv, app = _serve(study)
    app.ran, app.pkg, app.stdin = ran, pkg, stdin
    try:
        yield app
    finally:
        srv.shutdown()
        srv.server_close()


def _wait(app):
    for _ in range(200):
        if not app.jobs.running():
            return app.jobs.cur
        import time
        time.sleep(0.05)
    raise AssertionError("job still running")


def test_the_business_screen_reports_the_package_and_the_last_choice(biz):
    got = call(biz, "GET", "/api/business")[1]
    assert got["edition"] == "business" and got["installed"] is True and got["join"] is False
    assert got["choice"] is None and got["root"].endswith("team")
    assert call(biz, "POST", "/api/business/solo", {})[1] == {"choice": "solo"}
    assert call(biz, "GET", "/api/business")[1]["choice"] == "solo"


def test_without_the_package_nothing_starts_and_the_page_says_how(biz):
    biz.pkg["installed"] = False
    assert call(biz, "GET", "/api/business")[1]["installed"] is False
    assert call(biz, "POST", "/api/business/server", {})[0] == 400
    assert call(biz, "POST", "/api/business/join", {"url": "https://h", "code": "abcd"})[0] == 400
    assert biz.ran == []
    js = (server.ASSETS / "app.js").read_text(encoding="utf-8")
    assert "Keepfold never installs it by itself" in js


FP = ":".join(["ab", "cd", "ef", "01", "23", "45", "67", "89"] * 4)
BODY = {"url": "https://h:8443", "code": "kft_secretcode1234", "fingerprint": FP}


def test_join_says_it_is_coming_until_the_package_carries_it(biz):
    code, out, _, _ = call(biz, "POST", "/api/business/join", BODY)
    assert code == 400 and "coming in this release" in out["error"]
    assert biz.ran == []


@pytest.mark.parametrize("bad", [
    {**BODY, "url": "http://h"}, {**BODY, "code": "a b"}, {"url": "https://h", "code": "abcd1234"},
    {k: v for k, v in BODY.items() if k != "fingerprint"},
    {**BODY, "fingerprint": ""}, {**BODY, "fingerprint": FP[:-3]},
    {**BODY, "fingerprint": "zz" * 32},
    {**BODY, "fingerprint": FP + ":00"}, {**BODY, "fingerprint": 5}, {**BODY, "extra": 1}])
def test_join_refuses_a_missing_or_malformed_body(biz, bad):
    biz.pkg["join"] = True
    assert call(biz, "POST", "/api/business/join", bad)[0] == 400
    assert biz.ran == []


@pytest.mark.parametrize("fp", [FP, FP.replace(":", ""), FP.upper(), " " + FP + " "])
def test_join_takes_the_fingerprint_with_or_without_colons(biz, fp):
    biz.pkg["join"] = True
    assert call(biz, "POST", "/api/business/join", {**BODY, "fingerprint": fp})[0] == 200
    _wait(biz)
    assert biz.ran[0][-2:] == ["--fingerprint", FP.replace(":", "")]  # one form, lower case


def test_join_passes_the_code_on_stdin_never_in_the_arguments_or_the_job_lines(biz):
    biz.pkg["join"] = True
    assert call(biz, "POST", "/api/business/join", BODY)[0] == 200
    job = _wait(biz)
    (args,) = biz.ran
    assert args[1:4] == ["business", "join", "https://h:8443"] and "--code" not in args
    assert BODY["code"] not in " ".join(args)  # the process list and the "running:" line show these
    assert biz.stdin == [b"kft_secretcode1234\n"]
    assert job.error is None
    # the job's lines (what the page polls) and its result never hold the code
    assert job.lines and all(BODY["code"] not in ln for ln in job.lines)
    assert BODY["code"] not in json.dumps(call(biz, "GET", "/api/job")[1])
    assert BODY["code"] not in json.dumps(job.result)
    assert call(biz, "GET", "/api/business")[1]["choice"] == "joined"


def test_run_proc_hands_its_input_to_the_child_on_stdin_only(tmp_path):
    """The real thing: the child reads the secret from stdin; its command line holds none."""
    import sys
    script = tmp_path / "child.py"
    script.write_text("import sys\nprint('argv', sys.argv[1:])\nprint('stdin', sys.stdin.read())\n",
                      encoding="utf-8")
    job = server.Job("t", "business", False)
    out = actions.run_proc(job, [sys.executable, str(script), "join"], input=b"kft_s3cret\n")
    assert out["ok"] and "stdin kft_s3cret" in out["lines"]
    assert "argv ['join']" in out["lines"] and "kft_s3cret" not in job.lines[0]  # "running: …"
    # without input the child's stdin is closed, as before
    none = actions.run_proc(job, [sys.executable, str(script)])
    assert none["ok"] and "stdin" in none["lines"]


def test_the_job_drops_any_line_that_echoes_the_code(biz, monkeypatch):
    biz.pkg["join"] = True
    monkeypatch.setattr(actions, "run_proc", lambda job, args, env=None, input=None: {
        "ok": True, "lines": ["Joined", "oops " + BODY["code"]]})
    call(biz, "POST", "/api/business/join", BODY)
    assert _wait(biz).result["lines"] == ["Joined"]


def test_the_join_form_has_the_fingerprint_field_and_sends_it():
    js = (server.ASSETS / "app.js").read_text(encoding="utf-8")
    assert "Server fingerprint (from your admin’s Settings page)" in js
    assert "{ url: BIZ.url, code: BIZ.code, fingerprint: BIZ.fingerprint }" in js


def test_running_the_server_inits_the_team_folder_then_serves_in_its_own_process(biz):
    assert call(biz, "POST", "/api/business/server", {})[0] == 200
    job = _wait(biz)
    assert job.error is None
    init, popen = biz.ran
    assert init[1:3] == ["business", "init"] and init[3].endswith("team")
    assert popen[0] == "popen" and popen[1][1:3] == ["business", "serve"]
    assert call(biz, "GET", "/api/business")[1]["choice"] == "server"


def test_the_package_probe_finds_no_package_in_this_environment(monkeypatch):
    from keepfold import seams
    monkeypatch.setattr(seams, "plugins", lambda group: [])
    assert setup_routes.business_package() == {"installed": False, "join": False}


# ---- the Personal Home in a real page ----------------------------------------------------------

PROBE = r"""(async () => {
  const $ = (id) => document.getElementById(id), sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  for (let i = 0; i < 200 && !document.querySelector('#home-row-b .board'); i++) await sleep(50);
  const heads = (root) => [...root.querySelectorAll('.board h2')].map((h) => h.textContent);
  return { heads: heads($('view-home')), tabs: [...document.querySelectorAll('[role=tab]')].map((t) => t.id),
    rowA: heads($('home-row-a')), rowB: heads($('home-row-b')),
    people: [...$('home-row-b').querySelectorAll('.brow .ttl')].map((t) => t.textContent),
    pin: !!document.querySelector('.home-pin .linkbtn') };
})()"""  # noqa: E501  (JavaScript)


def _person_vault(tmp_path) -> Path:
    root = tmp_path / "me"
    (root / ".keepfold").mkdir(parents=True)
    (root / "catalog.yaml").write_text("schema: 1\ndomains: []\n", encoding="utf-8")
    (root / "people").mkdir()
    (root / "people" / "ana.md").write_text(
        '---\nid: ana\nkind: person\nprivate: false\n'
        'title: "Ana <b>Rao</b>"\nsummary: "Runs the lab"\n---\n'
        "# Ana\n", encoding="utf-8")
    return root


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("edition, row_a, row_b", [
    ("personal", ["Live feed", "Recent AI chats", "Quick chat"],
     ["Open loops", "People", "Journal"]),
    ("business", ["Live feed", "Recent AI chats", "Quick chat"],
     ["Open loops", "People", "Journal"])])
def test_the_personal_home_shows_its_boards_and_no_study(tmp_path, monkeypatch, edition,
                                                         row_a, row_b):
    from test_dashboard_js import _run
    _quiet(monkeypatch)
    root = _person_vault(tmp_path)
    flags.set_edition(edition)
    srv, app = _serve(root)
    try:
        out = _run(tmp_path, None, url=f"http://127.0.0.1:{app.port}/?t={app.token}", probe=PROBE)
    finally:
        srv.shutdown()
        srv.server_close()
    p = out["probe"]
    assert out["errors"] == [], out
    assert p["rowA"] == row_a and p["rowB"] == row_b, p
    assert "tab-study" not in p["tabs"] and not p["pin"], p
    assert p["people"] == ["Ana Rao"], p  # the server strips the markup; the page sets text
    assert "Exams and deadlines" not in p["heads"] and "Back on your mind" not in p["heads"], p
