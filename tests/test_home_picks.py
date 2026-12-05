"""W4 PICKS (PLAN §13.1): Home follows the picks (pin, then the last 30 days' activity, then pick
order), Settings > About you changes the picks and the goal lines (through keepfold_patch), the
starter playbooks copy as the user's own pages, and no pick reaches prime, context or the X-ray.
Made-up vaults only."""

import json

import pytest
from conftest import tiers
from test_app import _serve, call
from test_dashboard_js import _run
from test_home_layout import _new_vault, _quiet, _row

from keepfold import cli, dashboard, intent, logwriter
from keepfold.app import server
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

GOAL = "Clear the GATE exam by Feb 2027"
HOSTILE = '<img src=x onerror=alert(1)> "quoted" [x](http://evil.test)'


@pytest.fixture
def fresh(tmp_path):
    root = tmp_path / "Keepfold"
    cli._init(root, default=True)
    return root


def _goals(root):
    return (root / "me" / "goals.md").read_text(encoding="utf-8")


def test_recent_signals_count_only_the_last_30_days():
    rows = [_row("p-old", "project", day="2025-01-01"), _row("p", "project"),
            _row("c", "concept", day="2025-01-01")]
    recent: dict = {}
    s = dashboard.signals(rows, [{"kind": "grade", "day": "2026-11-12"}], "2026-11-13", True,
                          recent)
    assert recent == {"study": 1, "build": 1, "research": 0}
    assert s == {"study": 3, "build": 3, "research": 0}
    assert dashboard.signals(rows, [], "2026-11-13", False, recent)["study"] == 0
    assert recent["study"] == 0


def test_group_order_follows_the_picks_and_goals_name_none():
    assert intent.group_order(["goals", "working", "student", "learning", "remember"]) == [
        "build", "study"]
    assert intent.group_order([]) == [] == intent.group_order(["goals", "remember"])


def test_home_carries_the_pick_order_and_study_from_day_one(tmp_path, monkeypatch):
    _quiet(monkeypatch)
    srv, app = _serve(_new_vault(tmp_path))
    try:
        home = call(app, "GET", "/api/home")[1]
        assert home["pick_order"] == [] and home["studies"] is False  # no pick: today's order
        assert home["recent_signals"] == {"study": 0, "build": 0, "research": 0}
        v = Vault(app.root)
        intent.save(v, ["goals", "research", "student"])
        home = call(app, "GET", "/api/home")[1]
        assert home["pick_order"] == ["research", "study"] and home["studies"] is True
        intent.save(v, ["working"])
        home = call(app, "GET", "/api/home")[1]
        assert home["pick_order"] == ["build"] and home["studies"] is False
        intent.save(v, [])  # Skip
        assert call(app, "GET", "/api/home")[1]["pick_order"] == []
    finally:
        srv.shutdown()
        srv.server_close()


PROBE = r"""(async () => {
  const $ = (id) => document.getElementById(id), sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  for (let i = 0; i < 200 && !document.querySelector('.home-pin .linkbtn'); i++) await sleep(50);
  return { heads: [...$('view-home').querySelectorAll('.board h2')].map((h) => h.textContent)
    .filter((t) => ['Exams and deadlines', 'Open loops', 'Back on your mind'].includes(t)) };
})()"""  # noqa: E501  (JavaScript)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("picks, heads", [
    ([], ["Open loops", "Back on your mind"]),  # Skip: today's order
    (["research", "working"], ["Back on your mind", "Open loops"]),
    (["goals", "student", "research"], ["Exams and deadlines", "Back on your mind", "Open loops"])])
def test_an_empty_home_orders_its_boards_by_the_picks(tmp_path, monkeypatch, picks, heads):
    """Nothing is hidden by a pick, Study shows on day one for a student."""
    _quiet(monkeypatch)
    root = _new_vault(tmp_path)
    intent.save(Vault(root), picks)
    srv, app = _serve(root)
    try:
        out = _run(tmp_path, None, url=f"http://127.0.0.1:{app.port}/?t={app.token}", probe=PROBE)
    finally:
        srv.shutdown()
        srv.server_close()
    assert out["errors"] == [] and out["probe"]["heads"] == heads, out


def test_about_you_changes_the_picks_only_in_intent_json(fresh):
    app = server.App(fresh)
    assert app.about()["picks"] == []
    assert app.about_picks({"picks": ["working", "goals"]}) == {"picks": ["working", "goals"]}
    assert json.loads((fresh / intent.FILE).read_text(encoding="utf-8")) == {
        "picks": ["working", "goals"]}
    assert app.about()["picks"] == ["working", "goals"]
    for bad in ({}, {"picks": ["fun"]}, {"picks": ["goals", "goals"]}, {"picks": "goals"},
                {"picks": [], "x": 1}):
        with pytest.raises(ValueError):
            app.about_picks(bad)


def test_goal_edits_use_keepfold_patch_and_stay_confirmed(fresh):
    app = server.App(fresh)
    out = app.about_goal({"op": "add", "text": f"  {GOAL} "})
    assert [g["text"] for g in out["goals"]] == [GOAL]
    assert tiers(fresh) == {GOAL: "confirmed"}  # the user's own words, never (ask)
    gid = out["goals"][0]["id"]
    out = app.about_goal({"op": "revise", "id": gid, "text": "Clear GATE by Jan 2027"})
    assert [g["text"] for g in out["goals"]] == ["Clear GATE by Jan 2027"]
    assert app.about()["goals"] == out["goals"]
    out = app.about_goal({"op": "retire", "id": out["goals"][0]["id"]})
    assert out["goals"] == []
    assert "Clear GATE by Jan 2027" in _goals(fresh).split("## Past", 1)[1]
    for bad in ({"op": "add", "text": ""}, {"op": "add", "text": "x" * 301},
                {"op": "revise", "id": "c-nope", "text": "x"}, {"op": "retire", "id": "c-nope"},
                {"op": "drop"}):
        with pytest.raises(ValueError):
            app.about_goal(bad)


def test_a_hostile_goal_is_kept_as_text_only(fresh):
    app = server.App(fresh)
    with pytest.raises(ValueError):  # the vault refuses an image or a hidden instruction
        app.about_goal({"op": "add", "text": HOSTILE})
    quote = 'Pass "Operating Systems" <b>first</b> & fast'
    out = app.about_goal({"op": "add", "text": quote})
    assert [g["text"] for g in out["goals"]] == [quote]  # the page sets it with textContent
    js = (server.ASSETS / "app.js").read_text(encoding="utf-8")
    body = js[js.index("function renderAbout"):js.index("const RENDER =")]
    assert "innerHTML" not in body and "insertAdjacentHTML" not in body


def test_the_gallery_is_ticked_by_the_picks_and_copies_as_the_users_page(tmp_path, monkeypatch):
    _quiet(monkeypatch)
    root = _new_vault(tmp_path)
    srv, app = _serve(root)
    try:
        none = call(app, "GET", "/api/about")[1]["playbooks"]
        assert len(none) >= 5 and not any(p["ticked"] for p in none)
        call(app, "POST", "/api/about/picks", {"picks": ["working"]})
        got = call(app, "GET", "/api/about")[1]["playbooks"]
        assert {p["id"] for p in got if p["ticked"]} == set(intent.PLAYBOOKS["working"])
        assert set(intent.PLAYBOOKS["working"]) <= {p["id"] for p in got}
        pid = intent.PLAYBOOKS["working"][0]
        code, out, _, _ = call(app, "POST", "/api/playbooks/copy", {"id": pid})
        assert code == 200
        text = Vault(root).path_for("note", out["id"]).read_text(encoding="utf-8")
        assert "playbook" in text
        assert call(app, "POST", "/api/about/picks", {"picks": ["fun"]})[0] == 400
        assert call(app, "POST", "/api/about/goal", {"op": "add", "text": "A goal"},
                    token=False)[0] in (401, 403)
    finally:
        srv.shutdown()
        srv.server_close()


def test_no_pick_string_reaches_prime_context_or_the_xray(fresh):
    app = server.App(fresh)
    app.about_goal({"op": "add", "text": GOAL})

    def served():
        k = Keepfold(Vault(fresh))
        return (k.keepfold_prime("what do you know about me?")["context"],
                k.keepfold_context(scope="all")["context"])
    app.about_picks({"picks": ["student", "research", "remember"]})
    with_picks = served()
    (fresh / intent.FILE).unlink()
    assert served() == with_picks
    app.about_picks({"picks": ["student", "research", "remember"]})
    logwriter.flush()
    xr = (fresh / ".keepfold" / "xray.jsonl").read_text(encoding="utf-8")
    for text in (*with_picks, xr):
        assert "picks" not in text and "intent.json" not in text
        assert "I’m a student" not in text and "Researching" not in text
