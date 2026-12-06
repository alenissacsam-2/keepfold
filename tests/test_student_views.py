"""Tests that need a date or a result, and plans past their deadline (planner.unsettled,
planner.overdue_plans): Today.md and the start card, the /keepfold home card, the dashboard's
`unsettled` rows and Home's settle clicks (POST /api/home/settle), the one ask on a full prime,
and the stale skill check. Made-up vaults only; fake LOCALAPPDATA and HOME (conftest)."""

import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from conftest import FakeEmbed, git
from test_app import _serve, call
from test_dashboard_js import _run  # at import: it reads the real browser environment
from test_home import _note

from keepfold import dashboard, doctor, planner, render, semantic
from keepfold.events import EventLog, local_day
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

ROOT = Path(__file__).resolve().parents[1]
TODAY = date.fromisoformat(local_day(datetime.now(UTC)))


def _day(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


def _a(id, outcome="pending", when=None, **kw):
    return {"id": id, "company": kw.get("company", id.title()), "kind": kw.get("kind", "oa"),
            "date": when, "outcome": outcome, "title": kw.get("title"), "tests": {},
            "private": kw.get("private", False)}


FOUR = [_a("past", when=_day(-3)), _a("nodate"), _a("old", "taken", _day(-20)),
        _a("future", when=_day(5)), _a("recent", "taken", _day(-3)),
        _a("hidden", when=_day(-3), private=True), _a("done", "pass", _day(-30))]


def _tests(root: Path) -> None:
    """The four kinds of test, a private one and a finished one, dated from today."""
    for a in FOUR:
        _note(root, "assessments", a["id"], {
            "title": f"{a['id'].title()} test", "company": a["company"], "kind": a["kind"],
            **({"date": a["date"]} if a["date"] else {}), "outcome": a["outcome"],
            **({"private": True} if a["private"] else {})})


# ---- planner ----

def test_unsettled_lists_no_date_date_passed_and_old_taken_only():
    rows = planner.unsettled(FOUR, TODAY)
    assert [(r["id"], r["why"], r["date"], r["kind"]) for r in rows] == [
        ("past", "date passed", _day(-3), "assessment"), ("nodate", "no date", None, "assessment"),
        ("old", "result not out", _day(-20), "assessment")]
    # fix 12: a `taken` test 20 days on is asked about, one 3 days on is not
    assert "recent" not in {r["id"] for r in rows}
    assert rows[0]["title"] == "Past OA"  # no page title: the label, OA upper case
    # an undated `taken` test has no result clock: it is asked for its date, never forgotten
    [row] = planner.unsettled([_a("undated-taken", "taken")], TODAY)
    assert (row["id"], row["why"]) == ("undated-taken", "no date")


def test_overdue_plans_until_the_plan_ends(root_committed):
    root = root_committed
    _note(root, "tracks", "old-sprint", {"title": "Old sprint", "deadline": _day(-2)})
    _note(root, "tracks", "next-sprint", {"title": "Next sprint", "deadline": _day(9)})
    v = Vault(root)
    rows = planner.overdue_plans(v, TODAY)
    assert rows == [{"id": "old-sprint", "title": "Old sprint", "kind": "track",
                     "date": _day(-2), "why": "plan past deadline"}]
    assert planner.unsettled([], TODAY, rows) == rows
    v.set_field("track", "old-sprint", "status", "done")
    assert planner.overdue_plans(v, TODAY) == []


def test_assessment_label_upper_cases_oa():
    assert render._label({"company": "Acme", "kind": "oa"}) == "Acme OA"
    assert render._label({"company": "Practice OA", "kind": "oa"}) == "Practice OA"


# ---- Today.md, the start card and the home card ----

def test_today_md_puts_only_future_tests_under_coming_up():
    plan = [{"id": "old-sprint", "title": "Old sprint", "kind": "track", "date": _day(-2),
             "why": "plan past deadline"}]
    md = render.today_md(today=[], assessments=FOUR, as_of=_day(0), overdue=plan)
    coming = md.split("## Coming up\n", 1)[1].split("\n\n", 1)[0]
    assert coming == f"- Future OA · {_day(5)}"
    ask = md.split("## Needs a date or a result\n", 1)[1].split("\n\n", 1)[0]
    assert ask.splitlines() == ["- [[past]] (date passed)", "- [[nodate]] (no date)",
                                "- [[old]] (result not out)",
                                "- [[old-sprint]] (plan past deadline)"]
    assert "hidden" not in md and "Hidden" not in md and "date not set" not in md
    card = render.start_card(mode="learn", today=[], assessments=FOUR, open_mistakes=[],
                             date=_day(0), overdue=plan)
    assert f"**Coming up:** Future OA · {_day(5)}" in card
    assert ("**Needs a date or a result:** [[past]] (date passed); [[nodate]] (no date); "
            "[[old]] (result not out) +1 more") in card


def test_home_card_asks_about_plans_and_late_loops():
    card = render.home_card(domains=[], due=[], open_mistakes=0, undated=["past"],
                            overdue=["old-sprint"], late_loops=2)
    wait = next(ln for ln in card.splitlines() if ln.startswith("**Waiting for you:**"))
    assert "1 test needs a date (or a result): [[past]]" in wait
    assert "plan past its deadline: [[old-sprint]] (done?)" in wait
    assert "2 loops past due: done?" in wait


def test_home_start_counts_the_same_set(root_committed, monkeypatch):
    root = root_committed
    (root / "assessments" / "acme-oa-2026.md").unlink()
    _tests(root)
    _note(root, "tracks", "old-sprint", {"title": "Old sprint", "deadline": _day(-2)})
    _note(root, "loops", "call-bank", {"title": "Call the bank", "status": "open",
                                       "loop_type": "commitment", "due": _day(-10)})
    _note(root, "loops", "email-prof", {"title": "Email prof", "status": "open",
                                        "loop_type": "commitment", "due": _day(-3)})
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    out = Keepfold(Vault(root)).keepfold_start(mode="home")
    wait = next(ln for ln in out["display"].splitlines() if ln.startswith("**Waiting for you:**"))
    assert "3 tests need a date (or a result): [[old]], [[past]], [[nodate]]" in wait
    assert "plan past its deadline: [[old-sprint]] (done?)" in wait
    assert "1 loop past due: done?" in wait  # 10 days late counts, 3 days does not


# ---- the dashboard ----

def test_build_data_keeps_future_tests_and_lists_the_rest_as_unsettled(root_committed):
    root = root_committed
    (root / "assessments" / "acme-oa-2026.md").unlink()
    _tests(root)
    _note(root, "assessments", "evil", {"title": "<img src=x onerror=alert(1)> [x](http://e.x)",
                                        "outcome": "pending"})
    _note(root, "tracks", "old-sprint", {"title": "Old sprint", "deadline": _day(-2)})
    d = dashboard.build_data(Vault(root), now=datetime.now(UTC))
    assert [a["id"] for a in d["assessments"] if a["kind"] != "deadline"] == ["future"]
    rows = {r["id"]: r for r in d["unsettled"]}
    assert list(rows) == ["old", "past", "evil", "nodate", "old-sprint"]  # oldest first
    assert rows["past"] == {"id": "past", "title": "Past test", "kind": "assessment",
                            "date": _day(-3), "why": "date passed"}
    assert rows["nodate"]["why"] == "no date" and rows["nodate"]["date"] is None
    assert rows["old"]["why"] == "result not out"
    assert rows["old-sprint"] == {"id": "old-sprint", "title": "Old sprint", "kind": "track",
                                  "date": _day(-2), "why": "plan past deadline"}
    assert "<" not in rows["evil"]["title"] and "http" not in rows["evil"]["title"]
    # the snapshot carries them too; its CSP stays default-src 'none'
    page = dashboard.snapshot(Vault(root), now=datetime.now(UTC))
    assert '"unsettled":[' in page and "default-src 'none'" in page


# ---- POST /api/home/settle ----

@pytest.fixture
def app(root_committed, home):
    root = root_committed
    (root / ".keepfold").mkdir(exist_ok=True)
    _tests(root)
    _note(root, "tracks", "old-sprint", {"title": "Old sprint", "deadline": _day(-2)})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "tests")
    srv, a = _serve(root)
    yield a
    srv.shutdown()
    srv.server_close()


def _new(v, before):
    return [e for e in EventLog(v).iter_events() if e["id"] not in before]


@pytest.mark.parametrize(("id", "body", "field", "want"), [
    ("past", {"outcome": "pass"}, "outcome", "pass"),
    ("old", {"outcome": "unknown"}, "outcome", "unknown"),
    ("past", {"outcome": "taken"}, "outcome", "taken"),
    ("nodate", {"date": _day(4)}, "date", _day(4)),
    ("nodate", {"date": _day(-1)}, "date", _day(-1)),  # a past day is fine for a test
    ("old-sprint", {"date": _day(14)}, "deadline", _day(14)),
    ("old-sprint", {"plan": "done"}, "status", "done"),
])
def test_settle_writes_through_the_core_in_an_app_session(app, id, body, field, want):
    v = Vault(app.root)
    before = {e["id"] for e in EventLog(v).iter_events()}
    code, out, _, _ = call(app, "POST", "/api/home/settle", {"id": id, **body})
    assert code == 200, out
    kind = "track" if id == "old-sprint" else "assessment"
    assert out["id"] == id and out["kind"] == kind
    assert str(v.read(kind, id).fields[field]) == want
    new = _new(v, before)
    assert new[0]["kind"] == "open" and new[-1]["kind"] == "close"  # `keepfold undo` takes it
    assert new[0]["payload"]["client"] == "keepfold-app"
    left = {r["id"]: r["why"] for r in planner.unsettled(
        planner.assessments(v), TODAY, planner.overdue_plans(v, TODAY))}
    # a past date makes a test "date passed": still asked, now for its result
    assert left.get(id) == ("date passed" if body.get("date", "~") < _day(0) else None)


@pytest.mark.parametrize(("body", "said"), [
    ({"id": "nope", "outcome": "pass"}, "not in your notes folder"),
    ({"id": "hidden", "outcome": "pass"}, "not in your notes folder"),  # private: as if unknown
    ({"id": "../me/profile", "outcome": "pass"}, "not in your notes folder"),
    ({"id": 5, "outcome": "pass"}, "not in your notes folder"),
    ({"id": "old-sprint", "outcome": "pass"}, "Only a test"),
    ({"id": "past", "plan": "done"}, "Only a plan"),
    ({"id": "past", "outcome": "pending"}, "taken, pass, fail or unknown"),
    ({"id": "old-sprint", "plan": "dropped"}, "plan must be done"),
    ({"id": "past", "date": "2026-02-30"}, "Pick a date"),
    ({"id": "past", "date": "20261201"}, "Pick a date"),
    ({"id": "past", "date": None}, "Pick a date"),
    ({"id": "old-sprint", "date": _day(-1)}, "passed"),
    ({"id": "past", "outcome": "pass", "date": _day(1)}, "one of"),
    ({"id": "past"}, "one of"),
    ({"id": "past", "outcome": "pass", "extra": 1}, "one of"),
])
def test_settle_refuses_and_writes_nothing(app, body, said):
    v = Vault(app.root)
    before = {e["id"] for e in EventLog(v).iter_events()}
    pages = {p.name: p.read_bytes() for k in ("assessment", "track") for p in v.note_paths(k)}
    code, out, _, _ = call(app, "POST", "/api/home/settle", body)
    assert code == 400 and said in out["error"], out
    assert _new(v, before) == []
    assert {p.name: p.read_bytes() for k in ("assessment", "track")
            for p in v.note_paths(k)} == pages


def test_settle_keeps_the_post_guards(app):
    body = {"id": "past", "outcome": "pass"}
    assert call(app, "POST", "/api/home/settle", body, token=False)[0] == 401
    assert call(app, "POST", "/api/home/settle", body, origin="http://evil.example")[0] == 403
    assert call(app, "POST", "/api/home/settle", body, ctype="text/plain")[0] == 415
    assert call(app, "GET", "/api/home/settle")[0] == 405
    assert Vault(app.root).read("assessment", "past").fields["outcome"] == "pending"


# ---- the one ask on a full prime ----

def _prime(root, monkeypatch, related_only=False):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    return Keepfold(Vault(root)).keepfold_prime("hello there", related_only=related_only)


def test_a_full_prime_asks_once_about_two_at_most(root_committed, monkeypatch):
    root = root_committed
    (root / "assessments" / "acme-oa-2026.md").unlink()
    _tests(root)
    _note(root, "tracks", "old-sprint", {"title": "Old sprint", "deadline": _day(-2)})
    nxt = _prime(root, monkeypatch)["next"]
    assert ("If it fits, ask once how [[old]] and [[past]] went (or their dates) and record "
            "it: keepfold_log assessment_result, or set_field date.") in nxt
    assert "[[nodate]]" not in nxt and "old-sprint" not in nxt and "hidden" not in nxt
    assert "ask once" not in _prime(root, monkeypatch, related_only=True)["next"]


def test_a_prime_asks_if_an_overdue_plan_is_done(root_committed, monkeypatch):
    root = root_committed
    (root / "assessments" / "acme-oa-2026.md").unlink()
    _note(root, "tracks", "old-sprint", {"title": "Old sprint", "deadline": _day(-2)})
    nxt = _prime(root, monkeypatch)["next"]
    assert ("If it fits, ask once if [[old-sprint]] is done and record it: "
            "set_field status done.") in nxt


def test_a_prime_with_nothing_unsettled_adds_nothing(root_committed, monkeypatch):
    root = root_committed
    v = Vault(root)
    v.set_field("assessment", "acme-oa-2026", "date", _day(10))
    assert "ask once" not in _prime(root, monkeypatch)["next"]


# ---- fix 17: a stale uploaded skill ----

def _skill(folder: Path, body: str, front: str = "name: keepfold\n") -> None:
    (folder / "modes").mkdir(parents=True)
    (folder / "SKILL.md").write_bytes(f"---\n{front}---\n{body}".encode())
    (folder / "modes" / "graph.md").write_bytes(b"graph mode\n")


def test_a_stale_skill_copy_is_named(tmp_path, monkeypatch, home):
    shipped = tmp_path / "shipped"
    _skill(shipped, "# Keepfold\nnew text\n")
    local = Path(home / "LOCALAPPDATA")
    chat = local / "Claude-Data/claude_x/local-agent-mode-sessions/skills-plugin/a/b"
    chat = chat / "skills/keepfold"
    code = home / ".claude/plugins/cache/keepfold/keepfold/0.7.0/skills/keepfold"
    # no copy anywhere: nothing to say
    assert doctor.skill_copies(shipped=shipped) == {} and doctor.check_skills(shipped=shipped) == []
    _skill(chat, "# Keepfold\nold text\n", "name: keepfold\ndescription: x\n")
    # the Code copy differs only in its frontmatter (by design) and line endings
    _skill(code, "# Keepfold\r\nnew text\r\n", "name: keepfold\ndisable-model-invocation: true\n")
    assert doctor.skill_copies(shipped=shipped) == {"Claude Chat": False, "Claude Code": True}
    assert doctor.stale_skills(shipped=shipped) == [doctor.SKILL_STALE["Claude Chat"]]
    assert "upload it again" in doctor.SKILL_STALE["Claude Chat"]
    rows = doctor.check_skills(shipped=shipped)
    assert ("WARN", "Claude Chat skill", "older than this Keepfold",
            doctor.SKILL_STALE["Claude Chat"]) in rows
    assert ("PASS", "Claude Code skill", "same as this Keepfold", "") in rows
    # an old cached plugin version beside the current one is not stale; alone it is
    shutil.copytree(code, code.parents[2] / "0.6.0" / "skills" / "keepfold")
    assert doctor.skill_copies(shipped=shipped)["Claude Code"] is True
    (code / "modes" / "graph.md").write_text("graph mode, older\n", encoding="utf-8")
    shutil.rmtree(code.parents[2] / "0.6.0")
    assert doctor.SKILL_STALE["Claude Code"] in doctor.stale_skills(shipped=shipped)
    # this Keepfold has no skill to compare with: nothing is said
    assert doctor.skill_copies(shipped=tmp_path / "none") == {}


def test_the_repo_skill_matches_its_own_built_copies(tmp_path, home):
    """The plugin copy build_skills writes (extra frontmatter) counts as current."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import build_skills
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    out = tmp_path / "built"
    code, _ = build_skills.build(ROOT / "skills" / "keepfold" / "SKILL.md", out)
    dest = home / ".claude/plugins/cache/keepfold/keepfold/9.9.9/skills/keepfold"
    shutil.copytree(code.parent, dest)
    assert doctor.skill_copies() == {"Claude Code": True}
    five, _ = build_skills.build(ROOT / "skills" / "keepfold" / "SKILL.md", tmp_path / "f",
                                 five=True)
    shutil.rmtree(dest)
    shutil.copytree(five.parent, dest)
    assert doctor.skill_copies() == {"Claude Code": True}


# ---- the board in a real browser: rows, reasons and a click ----

SETTLE_PROBE = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const $ = (id) => document.getElementById(id);
  const out = {};
  const head = () => [...document.querySelectorAll('h3.feed-subj')].find((h) => h.textContent === 'Needs a date or a result');
  for (let i = 0; i < 200 && !head(); i++) await sleep(50);
  const board = head().closest('.board');
  out.board = board.querySelector('h2').textContent;
  out.first = board.querySelector('.board-body').firstElementChild === head();
  // a live update builds the board again: always look in the page
  const rows = () => [...document.querySelectorAll('.brow.settle')];
  out.rows = rows().map((r) => [r.querySelector('.ttl').textContent, r.querySelector('.sub').textContent,
    [...r.querySelectorAll('.acts button')].map((b) => [b.textContent, b.getAttribute('aria-label')])]);
  out.more = [...board.querySelectorAll('.foot .linkbtn')].map((b) => b.textContent);
  out.imgs = board.querySelectorAll('img').length;
  // Add date opens the inline date form; Esc closes it
  const btn = (title, text) => rows().find((r) => r.querySelector('.ttl').textContent === title)
    && [...rows().find((r) => r.querySelector('.ttl').textContent === title).querySelectorAll('.acts button')].find((b) => b.textContent === text);
  btn('Nodate test', 'Add date').click();
  const form = board.querySelector('.brow.settle form.date-form');
  out.form = !!form && form.querySelector('input').type === 'date' && document.activeElement === form.querySelector('input');
  form.querySelector('input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  out.escClosed = !board.querySelector('form.date-form');
  // Passed: the toast, and the row leaves with the next load
  btn('Past test', 'Passed').click();
  const t = $('toast');
  for (let i = 0; i < 200 && (t.hidden || !t.textContent.startsWith('Saved')); i++) await sleep(50);
  out.toast = t.textContent;
  for (let i = 0; i < 200 && rows().some((r) => r.querySelector('.ttl').textContent === 'Past test'); i++) await sleep(50);
  out.left = rows().map((r) => r.querySelector('.ttl').textContent);
  out.overflow = document.documentElement.scrollWidth > innerWidth;
  return out;
})()
"""  # noqa: E501  (JavaScript)

STATIC_PROBE = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const rows = () => [...document.querySelectorAll('.brow.settle')];
  for (let i = 0; i < 100 && !rows().length; i++) await sleep(50);
  return { rows: rows().map((r) => [r.querySelector('.ttl').textContent, r.querySelector('.sub').textContent,
    r.querySelectorAll('.acts button').length]) };
})()
"""  # noqa: E501  (JavaScript)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_home_board_lists_and_settles_unsettled_rows(tmp_path, monkeypatch):
    from test_home import FIXTURES as HOME_FIXTURES

    from keepfold import localllm
    from keepfold.app import server

    def no_runner(*a, **k):
        raise OSError("no runner in tests")

    monkeypatch.setattr(localllm, "_request", no_runner)
    monkeypatch.setattr(localllm, "_lms_exe", lambda cfg: None)
    monkeypatch.setattr(server, "_open", lambda url: None)
    root = tmp_path / "vault"
    shutil.copytree(HOME_FIXTURES / "vault_mini", root)
    (root / "assessments" / "acme-oa-2026.md").unlink()
    (root / ".keepfold").mkdir()
    _tests(root)
    _note(root, "tracks", "old-sprint", {"title": "Old sprint", "deadline": _day(-2)})
    _note(root, "assessments", "evil", {"title": "<img src=x onerror=alert(1)>",
                                        "outcome": "pending"})
    page = tmp_path / "snap.html"
    page.write_text(dashboard.snapshot(Vault(root), now=datetime.now(UTC)), encoding="utf-8")
    (tmp_path / "snap").mkdir()
    snap = _run(tmp_path / "snap", page, probe=STATIC_PROBE)
    assert snap["errors"] == []
    assert [r[2] for r in snap["probe"]["rows"]] == [0] * 4  # the snapshot shows no buttons
    srv, app = _serve(root)
    try:
        (tmp_path / "live").mkdir()
        out = _run(tmp_path / "live", None, url=f"http://127.0.0.1:{app.port}/?t={app.token}",
                   probe=SETTLE_PROBE)
    finally:
        srv.shutdown()
        srv.server_close()
    assert out["errors"] == []
    p = out["probe"]
    assert p["board"] == "Exams and deadlines" and p["first"]
    mon = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    fmt = lambda s: f"{int(s[8:])} {mon[int(s[5:7]) - 1]}"  # noqa: E731
    assert p["rows"] == [  # oldest first; the hostile title is stripped, so its id shows
        ["Old test", f"result not out, taken {fmt(_day(-20))}", [
            ["Passed", "Mark Old test passed"], ["Failed", "Mark Old test failed"],
            ["No result", "Mark Old test as no result"]]],
        ["Past test", f"date passed, {fmt(_day(-3))}", [
            ["Taken", "Mark Past test taken"], ["Passed", "Mark Past test passed"],
            ["Failed", "Mark Past test failed"], ["Not sure", "Mark Past test as not sure"]]],
        ["evil", "no date", [["Add date", "Add a date for evil"]]],
        ["Nodate test", "no date", [["Add date", "Add a date for Nodate test"]]]]
    assert p["more"][0] == "+ 1 more on Study"  # the plan past its deadline is the 5th
    assert p["imgs"] == 0 and p["form"] and p["escClosed"]
    assert p["toast"] == "Saved: Past test passed."
    assert "Past test" not in p["left"] and "Old sprint" in p["left"]  # it moved up
    assert not p["overflow"]
