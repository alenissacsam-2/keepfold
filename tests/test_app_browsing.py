"""`keepfold app` browsing: answers that hold counts only, the past-history scan and import
(mocked), the automatic-import and privacy settings, and `--private` offered only for LM
Studio's opt-in."""

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _app_helpers import ENTRY, call, wait_job
from _app_helpers import app as app
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault
from conftest import windows_browsers

from keepfold import ai_apps
from keepfold.app import actions, server, status

pytestmark = pytest.mark.usefixtures("home")

MARKERS = (b"TITLEMARKER", b"URLMARKER", b"SEARCHMARKER", b"markerdomain", b"EXCERPTMARKER")


# ---- browsing: counts only -----------------------------------------------------------------


def _browsing(home: Path, vault: Path) -> None:
    """Synthetic history and an inbox the old extension left, every text field carrying a
    marker."""
    from keepfold.browse.selftest import _chromium

    now = datetime.now(UTC) - timedelta(days=1)
    _chromium(
        home / "LOCALAPPDATA" / "Google" / "Chrome" / "User Data" / "Default" / "History",
        [
            (now, "https://markerdomain.example/URLMARKER", "Chess TITLEMARKER"),
            (
                now + timedelta(minutes=5),
                "https://www.google.com/search?q=SEARCHMARKER",
                "SEARCHMARKER - Google",
            ),
            (now + timedelta(minutes=9), "https://example.org/a", "Algebra TITLEMARKER"),
        ],
    )
    d = vault / ".keepfold" / "browse"
    d.mkdir(parents=True)
    rec = {
        "url": "https://markerdomain.example/x?URLMARKER=1",
        "title": "Read TITLEMARKER",
        "start": now.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "active_ms": 60000,
        "excerpt": "EXCERPTMARKER text",
        "kind": "page",
    }
    (d / f"inbox-{now:%Y-%m-%d}.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")


def test_browsing_answers_hold_counts_only(app, home, vault, monkeypatch):
    _browsing(home, vault)
    windows_browsers(monkeypatch)
    seen: list[bytes] = []
    for path in ("/api/status", "/api/browse", "/api/setup"):
        seen.append(call(app, "GET", path)[2])
    for path in ("/api/browse/scan", "/api/browse/process", "/api/browse/selftest"):
        code, _, raw, _ = call(app, "POST", path, {})
        assert code == 200, raw
        seen.append(raw)
        job = wait_job(app, seen)
        assert job["error"] is None, job
        if path.endswith("scan"):
            rows = job["result"]["rows"]
            assert rows[0]["source"] == "chrome/Default" and rows[0]["visits"] == 3
        if path.endswith("process"):
            assert job["result"]["counts"]  # numbers
            assert any((vault / "browse" / "private").glob("*.md"))  # it really ran
    seen.append(call(app, "GET", "/api/browse")[2])
    every = b"".join(seen)
    assert every and not [m for m in MARKERS if m in every]
    _, b, _, _ = call(app, "GET", "/api/browse")
    assert b["last_processed"] and "paired" not in b and "receiver" not in b


def test_past_history_scan_then_import_mocked(app, home, monkeypatch):
    from keepfold.browse import build, sources

    found = [
        sources.Source("chrome", "Default", home / "a"),
        sources.Source("comet", "Default", home / "b"),
    ]
    monkeypatch.setattr(sources, "discover", lambda *a, **k: found)
    monkeypatch.setattr(
        sources,
        "scan",
        lambda srcs, settings, tz=None: [
            {
                "source": "chrome/Default",
                "visits": 12,
                "searches": 2,
                "first": "2021-01-02",
                "last": "2026-11-16",
                "dropped": 1,
                "private": 3,
                "kept": 8,
                "maybe": 0,
            },
            {"source": "comet/Default", "error": "OSError", "why": "locked TITLEMARKER"},
        ],
    )
    runs = []

    def fake_run(v, srcs, settings, *, embed=None, runner=None, budget=None, progress=None, **kw):
        runs.append(([s.key for s in srcs], kw))
        for s in srcs:
            progress(s.key, 12, 12, None)
        return {
            "sources": len(srcs),
            "kept": 8,
            "private": 3,
            "dropped": 1,
            "private_written": 5,
            "public_written": 0,
            "days_from": "2020-12-28",
            "visible_to_claude": False,
        }

    monkeypatch.setattr(build, "run", fake_run)
    from keepfold import semantic

    call(app, "POST", "/api/browse/import", {"sources": ["chrome/Default"]})
    job = wait_job(app)  # no search model: it stops first and offers the download
    assert job["result"]["need"] == "embed" and "search model first" in job["result"]["lines"][0]
    assert runs == []
    monkeypatch.setattr(semantic, "load_embedder", lambda *a, **k: lambda texts: None)
    _, b, _, _ = call(app, "GET", "/api/browse")
    assert [s["key"] for s in b["history"]["sources"]] == ["chrome/Default", "comet/Default"]
    assert "visits" not in b["history"]["sources"][0]  # found by file; not read until a scan
    seen: list[bytes] = []
    call(app, "POST", "/api/browse/scan", {"from": "setup"})
    assert wait_job(app, seen)["section"] == "setup"
    _, s, raw, _ = call(app, "GET", "/api/setup")
    hs = s["history"]["sources"]
    assert hs[0]["visits"] == 12 and hs[0]["first"] == "2021-01-02" and hs[1]["error"] is True
    assert not s["history"]["done"]
    call(app, "POST", "/api/browse/import", {"sources": ["chrome/Default"]})
    job = wait_job(app, seen)
    assert [(k, {x: kw[x] for x in kw if x != "step"}) for k, kw in runs] == [
        (["chrome/Default"], {"takeout": None, "summaries": False})
    ]  # no `since`: all of it
    c = job["result"]["counts"]
    assert (c["days_written"], c["private_pages"], c["dropped"], c["local_model_used"]) == (
        5,
        5,
        1,
        False,
    )
    assert b"TITLEMARKER" not in raw + b"".join(seen)
    assert call(app, "POST", "/api/browse/import", {"sources": []})[0] == 400

    gate = threading.Event()

    def slow_run(v, srcs, settings, *, progress=None, **kw):
        progress(srcs[0].key, 1, 1, None)
        gate.wait(5)
        progress(srcs[0].key, 1, 1, None)  # Cancel is checked at each progress call
        raise AssertionError("not cancelled")

    monkeypatch.setattr(build, "run", slow_run)
    call(app, "POST", "/api/browse/import", {"sources": ["chrome/Default", "comet/Default"]})
    time.sleep(0.2)
    call(app, "POST", "/api/job/cancel", {})
    gate.set()
    job = wait_job(app)
    assert job["error"] is None and job["result"]["cancelled"]


def test_safe_keeps_numbers_and_dates_only():
    got = status.safe(
        {
            "n": 3,
            "ok": True,
            "day": "2026-11-17",
            "t": "2026-11-17T10:00:00Z",
            "title": "Chess TITLEMARKER",
            "url": "https://x.example/2026-11-17",
            "nested": {"a": 1},
        }
    )
    assert got == {"n": 3, "ok": True, "day": "2026-11-17", "t": "2026-11-17T10:00:00Z"}


def test_the_live_import_reads_new_history_quietly(app, vault, home, monkeypatch):
    """The app's live import (every 10 minutes): no job, only the browsers imported before,
    only after a first import, not with browse.auto_import_hours 0, not while a job runs or
    the browse lock is held, not without the search model. Whatever the last import's age."""
    from keepfold import semantic
    from keepfold.browse import build, sites, sources

    monkeypatch.setattr(
        sources,
        "discover",
        lambda *a, **k: [
            sources.Source("chrome", "Default", home / "a"),
            sources.Source("comet", "Default", home / "b"),
        ],
    )
    monkeypatch.setattr(semantic, "load_embedder", lambda *a, **k: lambda texts: None)
    runs = []
    monkeypatch.setattr(
        build,
        "run",
        lambda v, srcs, settings, **kw: (
            runs.append(sorted(s.key for s in srcs)) or {"sources": len(srcs)}
        ),
    )
    cfg = home / ".keepfold" / "config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text("browse: {}\n", encoding="utf-8")  # no browsers filter: every one found
    assert app.auto_import() is None  # never imported: the first import is the user's
    state = vault / build.STATE
    state.parent.mkdir(parents=True, exist_ok=True)
    old = (datetime.now(UTC) - timedelta(hours=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    state.write_text(json.dumps({"last_run": old}), encoding="utf-8")
    assert app.auto_import() is None  # no browser imported before: none is read unasked
    # the user ticked only comet in the import dialog: chrome stays unread though found
    state.write_text(
        json.dumps({"last_run": old, "sources": {"comet/Default": {"cursor": 1}}}), encoding="utf-8"
    )
    gate = threading.Event()
    app.jobs.start("Something else", "vault", lambda job: gate.wait(5))
    assert app.auto_import() is None  # another job runs
    gate.set()
    wait_job(app)
    with sites.busy(_vault(vault)):
        assert app.auto_import() is None  # a forget or deepen holds the browse lock
    cfg.write_text("browse:\n  auto_import_hours: 0\n", encoding="utf-8")
    assert app.auto_import() is None
    cfg.write_text("browse: {}\n", encoding="utf-8")
    from keepfold.app import status

    real = status.embedding
    monkeypatch.setattr(status, "embedding", lambda: {**real(), "downloaded": False})
    assert app.auto_import() is None  # no search model: the job would only stop at once
    monkeypatch.setattr(status, "embedding", lambda: {**real(), "downloaded": True})
    state.write_text(
        json.dumps(
            {
                "last_run": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "sources": {"comet/Default": {"cursor": 1}},
            }
        ),
        encoding="utf-8",
    )
    got = app.auto_import()  # a minute-old import: live all the same, and no job of its own
    assert got["live"]["sources"] == 1 and runs == [["comet/Default"]]
    assert app.jobs.cur.name == "Something else"


def test_an_untick_at_import_keeps_the_profile_out_of_automatic_imports(
    app, vault, home, monkeypatch
):
    """The import request's unticked keys go to browse.skip_profiles (other browse keys kept),
    the history list sends them as skip, auto_sources leaves them out; ticking again clears."""
    from keepfold import browse_serve
    from keepfold.browse import build, sources
    from keepfold.vault import Vault

    monkeypatch.setattr(
        sources,
        "discover",
        lambda *a, **k: [
            sources.Source("chrome", "Default", home / "a"),
            sources.Source("comet", "Default", home / "b"),
        ],
    )
    cfg = home / ".keepfold" / "config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text("browse:\n  auto_import_hours: 3\n", encoding="utf-8")
    state = vault / build.STATE
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(
        json.dumps({"sources": {"chrome/Default": {"cursor": 1}, "comet/Default": {"cursor": 1}}}),
        encoding="utf-8",
    )
    assert (
        call(
            app,
            "POST",
            "/api/browse/import",
            {"sources": ["comet/Default"], "skip": "chrome/Default"},
        )[0]
        == 400
    )
    call(
        app,
        "POST",
        "/api/browse/import",
        {"sources": ["comet/Default"], "skip": ["chrome/Default"]},
    )
    wait_job(app)  # no search model: the job stops first; the choice is saved all the same
    b = status.config()["browse"]
    assert b == {"auto_import_hours": 3, "skip_profiles": ["chrome/Default"]}
    _, got, _, _ = call(app, "GET", "/api/browse")
    assert [(s["key"], s["skip"]) for s in got["history"]["sources"]] == [
        ("chrome/Default", True),
        ("comet/Default", False),
    ]
    assert [s.key for s in browse_serve.auto_sources(Vault(vault))] == ["comet/Default"]
    call(app, "POST", "/api/browse/import", {"sources": ["comet/Default"], "from": "browse"})
    wait_job(app)  # Status's button sends no skip: the saved unticks stay
    assert status.config()["browse"]["skip_profiles"] == ["chrome/Default"]
    call(
        app,
        "POST",
        "/api/browse/import",
        {"sources": ["chrome/Default", "comet/Default"], "skip": []},
    )
    wait_job(app)
    assert status.config()["browse"]["skip_profiles"] == []
    assert [s.key for s in browse_serve.auto_sources(Vault(vault))] == [
        "chrome/Default",
        "comet/Default",
    ]


def test_process_now_reads_only_the_automatic_imports_profiles(vault, home, monkeypatch):
    """The app's Process now does what the popup's button does: only the profiles imported
    before, never one unticked or never ticked."""
    from keepfold import browse_serve
    from keepfold.browse import build, sources

    monkeypatch.setattr(
        sources,
        "discover",
        lambda *a, **k: [
            sources.Source(b, "Default", home / b) for b in ("chrome", "comet", "edge")
        ],
    )
    cfg = home / ".keepfold" / "config.yaml"
    cfg.parent.mkdir(exist_ok=True)
    cfg.write_text("browse:\n  skip_profiles: [comet/Default]\n", encoding="utf-8")
    state = vault / build.STATE
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(
        json.dumps({"sources": {"chrome/Default": {}, "comet/Default": {}}}), encoding="utf-8"
    )
    got = []
    monkeypatch.setattr(
        browse_serve, "run_import", lambda v, srcs=None: got.append([s.key for s in srcs]) or {}
    )
    actions.browse_process(server.Job("p", "browse", False), vault)
    assert got == [["chrome/Default"]]


def _vault(root):
    from keepfold.vault import Vault

    return Vault(root)


def test_auto_import_setting_saved_and_checked(app, home):
    assert call(app, "GET", "/api/browse")[1]["settings"]["auto_import_hours"] == 6
    assert call(app, "POST", "/api/browse/auto", {"hours": 12})[0] == 200
    from keepfold import taint

    assert taint.config()["browse"]["auto_import_hours"] == 12
    assert call(app, "GET", "/api/browse")[1]["settings"]["auto_import_hours"] == 12
    assert call(app, "POST", "/api/browse/auto", {"hours": 0})[0] == 200
    for bad in (-1, 169, "6", True, None):
        assert call(app, "POST", "/api/browse/auto", {"hours": bad})[0] == 400
    assert taint.config()["browse"]["auto_import_hours"] == 0
    assert call(app, "POST", "/api/browse/auto", {"hours": 6}, token="wrong")[0] == 401


def test_the_extension_routes_are_gone(app, vault):
    """0.3.2 removed the capture extension: no pairing, in-app receiver or setup route."""
    for path in ("/api/browse/pair", "/api/browse/receiver", "/api/browse/setup"):
        assert call(app, "POST", path, {"on": True})[0] == 404, path
    assert call(app, "POST", "/api/open", {"what": "extension"})[0] == 400
    assert not (vault / ".keepfold" / "browse" / "token").exists()


def test_browse_settings_saved_and_checked(app, home):
    body = {
        "visible_to_claude": False,
        "adult": "private",
        "sensitive": "private",
        "deny": "a.example\nB.example",
        "allow": [],
        "private": ["c.example"],
    }
    assert call(app, "POST", "/api/browse/settings", body)[0] == 200
    from keepfold import taint

    b = taint.config()["browse"]
    assert b["deny_domains"] == ["a.example", "b.example"] and b["adult"] == "private"
    assert call(app, "POST", "/api/browse/settings", {**body, "adult": "x"})[0] == 400
    assert call(app, "POST", "/api/browse/settings", {**body, "deny": "a b/c"})[0] == 400
    assert "hide_ids" not in app.browse()["settings"]


def test_privacy_switch_saves_only_hide_ids(app, home):
    from keepfold import taint

    assert call(app, "GET", "/api/connect")[1]["hide_ids"] is True  # on unless saved off
    taint.write_config({"privacy": {"hide_id_types": ["pan"]}, "browse": {"adult": "skip"}})
    assert call(app, "POST", "/api/privacy", {"hide_ids": "no"})[0] == 400
    assert call(app, "POST", "/api/privacy", {"hide_ids": False, "x": 1})[0] == 400
    assert call(app, "POST", "/api/privacy", {"hide_ids": False})[0] == 200
    cfg = taint.config()
    assert cfg["privacy"] == {"hide_id_types": ["pan"], "hide_ids": False}
    assert cfg["browse"] == {"adult": "skip"}
    assert call(app, "GET", "/api/connect")[1]["hide_ids"] is False


# ---- private browse search: --private only for LM Studio's opt-in ---------------------------


def _private_on(home, on=True):
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        f"vault: x\nbrowse:\n  private_mcp: {'true' if on else 'false'}\n", encoding="utf-8"
    )


def _home_bytes(home) -> bytes:
    return b"".join(
        p.read_bytes() for p in home.rglob("*") if p.is_file() and ".keepfold" not in p.parts
    )


def test_no_target_writes_private_but_lm_studio_opt_in(home):
    for t in ai_apps.targets():  # every app found on this (temp) computer
        for p in t.paths():
            p.parent.mkdir(parents=True, exist_ok=True)
    for d in (
        ".claude",
        ".gemini",
        ".codex",
        "APPDATA/Claude",  # Claude Desktop on Windows,
        "Library/Application Support/Claude",
        ".config/Claude",
    ):  # macOS, Linux
        (home / d).mkdir(parents=True, exist_ok=True)
    ids = [t.id for t in ai_apps.targets()]
    assert all(ai_apps.by_id()[i].detect() for i in ids)
    done = ai_apps.apply_all(dict.fromkeys(ids, True), ENTRY)
    assert {r["id"] for r in done if r["change"] != "error"} == set(ids), done
    assert b"--private" not in _home_bytes(home)

    for on in (False, True):  # the opt-in: refused for all while off, LM Studio only when on
        _private_on(home, on)
        for i in ids:
            rows = ai_apps.plan_all({i: "private"}, ENTRY)
            if on and i == "lmstudio":
                assert [r["change"] for r in rows] == ["update"]
            else:
                assert [r["change"] for r in rows] == ["error"], (i, rows)
                assert ai_apps.apply_all({i: "private"}, ENTRY) == []
        assert b"--private" not in _home_bytes(home)
    ai_apps.apply_all({"lmstudio": "private"}, ENTRY)
    lms = home / ".lmstudio" / "mcp.json"
    assert json.loads(lms.read_text())["mcpServers"]["keepfold"]["args"][-1] == "--private"
    assert ai_apps.by_id()["lmstudio"].private()
    rest = [
        p
        for p in home.rglob("*")
        if p.is_file() and p != lms and ".keepfold" not in p.parts and not p.name.endswith(".bak")
    ]
    assert not [p for p in rest if b"--private" in p.read_bytes()]
    ai_apps.apply_all({"lmstudio": True}, ENTRY)  # unticking the opt-in takes it out
    assert "--private" not in lms.read_text() and not ai_apps.by_id()["lmstudio"].private()


def test_connect_offers_private_only_for_lm_studio_when_on(app, home):
    (home / ".lmstudio").mkdir()
    rows = {r["id"]: r for r in call(app, "GET", "/api/connect")[1]["targets"]}
    assert not any(r["private_offer"] for r in rows.values())
    code, plan, _, _ = call(app, "POST", "/api/connect/plan", {"want": {"lmstudio": "private"}})
    assert code == 200 and plan["rows"][0]["change"] == "error"
    assert call(app, "POST", "/api/connect/plan", {"want": {"cursor": "private"}})[0] == 400
    _private_on(home)
    rows = {r["id"]: r for r in call(app, "GET", "/api/connect")[1]["targets"]}
    assert [i for i, r in rows.items() if r["private_offer"]] == ["lmstudio"]
    assert call(app, "POST", "/api/connect/apply", {"want": {"lmstudio": "private"}})[0] == 200
    assert wait_job(app)["error"] is None
    rows = {r["id"]: r for r in call(app, "GET", "/api/connect")[1]["targets"]}
    assert rows["lmstudio"]["private"] and rows["lmstudio"]["connected"]


def test_browsing_privacy_defaults_and_categories(app, home):
    from keepfold import taint
    from keepfold.browse import lists

    s = call(app, "GET", "/api/browse")[1]["settings"]
    assert s["visible_to_claude"] is False and s["private_mcp"] is False  # a new user
    assert s["hidden_from_claude"] == s["categories"] == list(lists.CATEGORIES)
    assert s["skip_categories"] == ["adult"]

    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        "vault: V\nrerank: false\nbrowse:\n  browsers: [chrome]\n", encoding="utf-8"
    )
    body = {
        "visible_to_claude": True,
        "private_mcp": True,
        "deny": [],
        "allow": [],
        "private": [],
        "hidden_from_claude": ["health", "adult"],
        "skip_categories": ["adult", "betting"],
    }
    assert call(app, "POST", "/api/browse/settings", body)[0] == 200
    c = taint.config()
    assert c["vault"] == "V" and c["rerank"] is False and c["browse"]["browsers"] == ["chrome"]
    b = c["browse"]
    assert "hidden_from_claude" not in b and b["private_mcp"] is True  # C9: the allowlist
    assert b["cloud_categories"] == [x for x in lists.CATEGORIES if x not in ("adult", "health")]
    assert b["skip_categories"] == ["adult", "betting"]
    assert (b["adult"], b["sensitive"]) == ("skip", "private")  # legacy pair kept in step
    s = call(app, "GET", "/api/browse")[1]["settings"]
    assert (
        s["visible_to_claude"]
        and s["private_mcp"]
        and s["skip_categories"] == ["adult", "betting"]
        and s["hidden_from_claude"] == ["adult", "health"]
    )

    for bad in (
        {"skip_categories": ["cats"]},
        {"hidden_from_claude": "health"},
        {"private_mcp": "yes"},
    ):
        assert call(app, "POST", "/api/browse/settings", {**body, **bad})[0] == 400
    assert call(app, "POST", "/api/browse/settings", {**body, "private_mcp": False})[0] == 200
    assert taint.config()["browse"]["private_mcp"] is False
