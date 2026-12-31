# ruff: noqa: F811
"""The dashboard data: first run and studies, leeches, answer time, change chains and the snapshot.
Part 2 of 2; the shared setup is in _dashboard_helpers.py."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _dashboard_helpers import (  # noqa: F401  (fixtures)
    ASSETS,
    BRAIN_JS,
    FIXTURES,
    NOW,
    _dash_parts,
    _fonts_in,
    _note,
    root,
)

from keepfold import dashboard, levels, planner
from keepfold.catalog import Catalog
from keepfold.dashboard import data as dash_data
from keepfold.dashboard import guide as dash_guide
from keepfold.events import EventLog
from keepfold.vault import Vault

# uv's cache and Pythons, read before conftest points these at a temp home (wheel test only;
# macOS and Linux keep them under HOME)
UV_ENV = {
    k: os.environ[k]
    for k in ("APPDATA", "LOCALAPPDATA", "HOME", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR")
    if k in os.environ
}


# ---- v7 review D: personal data, help in the wheel, honest labels, first run, a11y --------


def _empty_vault(tmp_path) -> Path:
    r = tmp_path / "empty"
    r.mkdir()
    (r / "catalog.yaml").write_text("schema: 1\ndomains: []\n", encoding="utf-8")
    return r


def test_plan_title_comes_from_the_track(root):
    s = dashboard.build_data(Vault(root), now=NOW)["plans"][0]
    assert s["title"] == "Test sprint"


@pytest.mark.slow  # builds the wheel, about 7 s
def test_help_files_ship_in_the_wheel(tmp_path, monkeypatch):
    # an installed Keepfold has no checkout, so the Help tab reads the wheel's copies
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("needs uv")
    repo = Path(__file__).resolve().parent.parent
    out = tmp_path / "wheel"
    r = subprocess.run(
        [uv, "build", "--wheel", "--offline", "--out-dir", str(out)],
        cwd=repo,
        capture_output=True,
        text=True,
        env=os.environ | UV_ENV,
    )
    assert r.returncode == 0, r.stderr
    [whl] = out.glob("*.whl")
    assets = tmp_path / "site" / "keepfold" / "assets"
    with zipfile.ZipFile(whl) as z:
        names = set(z.namelist())
        assert {"keepfold/assets/help/help.md", "keepfold/assets/help/GUIDE.md"} <= names
        z.extractall(tmp_path / "site", [n for n in names if n.startswith("keepfold/assets/help/")])
    monkeypatch.setattr(dash_guide, "ASSETS", assets)
    monkeypatch.setattr(dash_guide, "REPO", tmp_path / "not-a-checkout")
    h = dashboard._help()
    assert h["commands_md"].startswith("# Help")
    assert any("**Hub / topic tree**" in r for r in h["glossary_md"].splitlines())
    monkeypatch.setattr(dash_guide, "ASSETS", tmp_path / "nothing")
    assert dashboard._help() == {"commands_md": None, "glossary_md": None}
    # 3 Dec: the skill ships too, so an installed Keepfold can say Claude's copy is stale
    from keepfold import doctor, update

    skill = [n for n in names if n.startswith("keepfold/assets/skill/")]
    assert {"keepfold/assets/skill/SKILL.md", "keepfold/assets/skill/modes/graph.md"} <= set(skill)
    with zipfile.ZipFile(whl) as z:
        z.extractall(tmp_path / "site", skill)
    monkeypatch.setattr(doctor, "SKILL_ASSET", assets / "skill")
    monkeypatch.setattr(update, "CHECKOUT", tmp_path / "not-a-checkout")
    copy = tmp_path / "home" / ".claude/plugins/cache/keepfold/keepfold/0.1.0/skills/keepfold"
    shutil.copytree(repo / "skills" / "keepfold", copy)
    assert doctor.skill_copies(local="", home=tmp_path / "home") == {"Claude Code": True}
    (copy / "modes" / "graph.md").write_text("older\n", encoding="utf-8")
    assert doctor.skill_copies(local="", home=tmp_path / "home") == {"Claude Code": False}


def test_readiness_carries_the_weighted_share_and_plain_counts(root, monkeypatch):
    # the weighted share under both names, beside the plain solid/total count
    monkeypatch.setattr(planner, "readiness", lambda *a: 0.25)
    r = dashboard.build_data(Vault(root), now=NOW)["assessments"][0]["readiness"]
    assert r["share"] == r["weighted"] == 0.25
    assert isinstance(r["solid"], int) and isinstance(r["total"], int)


def test_empty_vault_is_a_first_run_not_done(tmp_path):
    # an empty plan on a fresh vault is not "Done for today"
    d = dashboard.build_data(Vault(_empty_vault(tmp_path)), now=NOW)
    assert d["today"] == [] and d["first_run"] is True and d["plan_cleared"] is False


def test_studies_is_false_on_an_empty_vault(tmp_path):
    r = _empty_vault(tmp_path)
    assert dashboard.studies(Vault(r), []) is False
    d = dashboard.build_data(Vault(r), now=NOW)
    assert d["studies"] is False and d["imported"] is False


@pytest.mark.parametrize(
    ("folder", "page"),
    [("concepts", "arrays-basics"), ("tracks", "sprint-test"), ("assessments", "acme-oa-2026")],
)
def test_one_study_page_alone_means_studies(tmp_path, folder, page):
    r = _empty_vault(tmp_path)
    (r / folder).mkdir()
    shutil.copy(FIXTURES / "vault_mini" / folder / f"{page}.md", r / folder)
    assert dashboard.studies(Vault(r), []) is True  # the folders listed
    assert dashboard.build_data(Vault(r), now=NOW)["studies"] is True  # build_data's notes


def test_one_grade_alone_means_studies_until_voided(tmp_path):
    from keepfold.events import void_event

    r = _empty_vault(tmp_path)
    log = EventLog(Vault(r))
    g = log.append(
        session="cli",
        kind="grade",
        source="external",
        now=NOW,
        fields={"object": "concept:x", "verdict": "correct"},
    )
    assert dashboard.build_data(Vault(r), now=NOW)["studies"] is True
    void_event(log, session="cli", event_id=g["id"], reason="test", source="self")
    assert dashboard.studies(Vault(r), list(log.iter_events())) is False


def test_the_sample_vault_studies(tmp_path):
    from keepfold import sample

    r = _empty_vault(tmp_path)
    sample.seed(Vault(r), now=NOW)
    assert dashboard.build_data(Vault(r), now=NOW)["studies"] is True


def test_imported_pages_without_study(tmp_path):
    # someone who never studies, 20 chats in: no study features, and `imported`, so the page
    # shows them no Start here
    r = _empty_vault(tmp_path)
    for i in range(20):
        _note(
            r,
            "resources",
            f"chat-{i}",
            {"kind": "resource"},
            f"# Chat {i}\n\nTimeline: [[2026-03-01]] · Source: ChatGPT · Date: 2026-03-05\n",
        )
    d = dashboard.build_data(Vault(r), now=NOW)
    assert d["studies"] is False and d["imported"] is True


def test_empty_plan_is_done_only_after_work_today(tmp_path):
    r = _empty_vault(tmp_path)
    EventLog(Vault(r)).append(
        session="cli",
        kind="grade",
        source="external",
        now=NOW,
        fields={"object": "concept:x", "verdict": "correct"},
    )
    d = dashboard.build_data(Vault(r), now=NOW)
    assert d["first_run"] is False and d["plan_cleared"] is True
    d = dashboard.build_data(Vault(r), now=NOW + timedelta(days=2))
    assert d["first_run"] is False and d["plan_cleared"] is False


def test_day_is_the_keepfold_day_not_the_calendar_date(root):
    # at 01:30 local time it is still yesterday in Keepfold (04:00 rollover)
    late = datetime(2026, 11, 14, 1, 30).astimezone()
    d = dashboard.build_data(Vault(root), now=late)
    assert d["as_of"].startswith("2026-11-14") and d["day"] == "2026-11-13"


def test_today_ids_are_pages_the_owner_saved_today(root):
    # the brain's Today: never a page a Keepfold job rewrote today; an import by its item's date
    old = time.time() - 30 * 86400
    for p in root.rglob("*"):
        os.utime(p, (old, old))
    v = Vault(root)
    now = datetime.now().astimezone()
    day = dashboard.build_data(v, now=now)["day"]
    v.create_note("rollup", "2025-review", {"title": "2025 review"}, "# 2025 review\n")
    v.create_note("note", "algo-hub", {"title": "Algorithms", "tags": ["topic"]}, "# Algo\n")
    v.create_note(
        "resource",
        "old-obsidian",
        {"title": "Old", "date": "2024-03-01"},
        "# Old\n\nSource: Obsidian · Date: 2024-03-01\n\nText.\n",
    )
    v.create_note(
        "resource",
        "old-chat",
        {"title": "Chat"},
        "# Chat\n\nTimeline: [[algo-hub]] · Source: Claude · Date: 2024-03-02\n\nHi.\n",
    )
    v.create_note(
        "resource",
        "mail-today",
        {"title": "Mail", "date": day},
        f"# Mail\n\nSource: Gmail · Date: {day}\n\nText.\n",
    )
    v.create_note("note", "my-idea", {"title": "My idea"}, "# My idea\n\nMine.\n")
    v.create_note("note", "older-idea", {"title": "Older"}, "# Older\n")
    os.utime(v.path_for("note", "older-idea"), (old, old))
    d = dashboard.build_data(v, now=now)
    shown = {p["id"] for p in d["pages"]}
    assert {"2025-review", "algo-hub", "old-obsidian", "old-chat"} <= shown
    assert sorted(d["today_ids"]) == ["mail-today", "my-idea"]
    # in Today, Left and Right step through today's pages; elsewhere they turn
    assert "if (!todayStep(-1)) turn(" in BRAIN_JS and "if (!todayStep(1)) turn(" in BRAIN_JS


def test_session_receipts_get_readable_titles_and_ambient_ones_stay_out_of_today(root):
    """An AI chat's receipt (`<day>-ambient-<8>`) reads "Chat with an AI app, HH:MM" and is
    left out of Today (the pages it changed are there); a study session reads "Study session
    (mode), HH:MM" and stays. No Started line: the date from the id. The files are unchanged."""
    v = Vault(root)
    now = datetime.now().astimezone()
    day = dashboard.build_data(v, now=now)["day"]
    body = "# Session X\n\n- Mode: {m}\n- Started: {d} 14:05\n- Duration: 3 min\n\n## Changed\n"
    files = {
        f"{day}-ambient-0bkh1234": body.format(m="ambient", d=day),
        f"{day}-mock-ab12cd34": body.format(m="mock", d=day),
        "2026-01-02-ambient-zz99zz99": "# Session Y\n",
    }
    (root / "sessions").mkdir(exist_ok=True)
    for name, text in files.items():
        (root / "sessions" / f"{name}.md").write_text(text, encoding="utf-8")
    d = dashboard.build_data(v, now=now)
    titles = {p["id"]: p["title"] for p in d["pages"]}
    assert titles[f"{day}-ambient-0bkh1234"] == "Chat with an AI app, 14:05"
    assert titles[f"{day}-mock-ab12cd34"] == "Study session (mock), 14:05"
    assert titles["2026-01-02-ambient-zz99zz99"] == "Chat with an AI app, 2026-01-02"
    assert f"{day}-mock-ab12cd34" in d["today_ids"]
    assert f"{day}-ambient-0bkh1234" not in d["today_ids"]
    assert all(
        (root / "sessions" / f"{n}.md").read_text(encoding="utf-8") == t for n, t in files.items()
    )


def test_me_pages_get_friendly_titles(root):
    (root / "me" / "teaching-contract.md").write_text("---\nkind: me\n---\n# x\n", encoding="utf-8")
    pages = {p["id"]: p for p in dashboard.build_data(Vault(root), now=NOW)["pages"]}
    assert pages["teaching-contract"]["title"] == "Teaching contract"
    assert pages["profile"]["title"] == "Profile"  # a title field still wins


def test_snapshot_parses_build_the_same_dashboard(root):
    # notes served from the index snapshot (no file read, no YAML) give the same blob
    from keepfold import vault as vault_mod
    from keepfold.index import Index

    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    idx.refresh()
    idx.save_snapshot()
    dashboard.build(v, now=NOW)  # the brain keeps its first layout; compare after it
    for p in [p for p in vault_mod._PARSED if p.is_relative_to(root)]:
        del vault_mod._PARSED[p]  # a fresh process: nothing parsed yet
    want = dashboard.build_data(v, now=NOW)
    for p in [p for p in vault_mod._PARSED if p.is_relative_to(root)]:
        del vault_mod._PARSED[p]
    with dashboard._snapshot_parses(v):
        served = {p for p in vault_mod._PARSED if p.is_relative_to(root)}
        got = dashboard.build_data(v, now=NOW)
    assert served and got == want
    assert not served & set(vault_mod._PARSED)  # scoped: later reads parse the files again


# ---- L1: leeches and answer time (display only) --------------------------------------------


def _leech(root):
    """arrays-basics: learned 20 days ago, then forgotten on 5 later days (the fixture's
    correct a day ago does not clear it)."""
    log = EventLog(Vault(root))
    for i, verdict in enumerate(["correct"] + ["wrong"] * 5):
        log.append(
            session="cli",
            kind="grade",
            source="tutor",
            now=NOW - timedelta(days=20 - i),
            fields={"object": "concept:arrays-basics", "verdict": verdict},
        )


def test_a_leech_is_tagged_and_listed_for_someone_who_studies(root, monkeypatch):
    _leech(root)
    d = dashboard.build_data(Vault(root), now=NOW)
    why = (
        "A topic you keep forgetting: forgotten 5 times after you learned it. "
        "Simplify or split its note."
    )
    assert d["leeches"] == [{"id": "arrays-basics", "title": "Array basics", "lapses": 5}]
    assert d["details"]["arrays-basics"]["leech"] == why
    assert "leech" not in d["details"]["two-pointers"]
    assert all(i["why"] == why for i in d["today"] if i["id"] == "arrays-basics")
    monkeypatch.setattr(dash_data, "studies", lambda *a, **k: False)
    d = dashboard.build_data(Vault(root), now=NOW)
    assert d["leeches"] == [] and "leech" not in d["details"]["arrays-basics"]


def _timed(root, gaps):
    """One ask and its grade on two-pointers per gap (seconds), a day apart, oldest first."""
    log = EventLog(Vault(root))
    for i, gap in enumerate(gaps):
        t = NOW - timedelta(days=len(gaps) + 5 - i)
        a = log.append(
            session="cli",
            kind="ask",
            source="tutor",
            now=t,
            fields={"object": "concept:two-pointers", "question": "q"},
        )
        log.append(
            session="cli",
            kind="grade",
            source="tutor",
            now=t + timedelta(seconds=gap),
            fields={"ref": a["id"], "verdict": "correct"},
        )


@pytest.mark.parametrize(
    ("gaps", "want"),
    [
        ([10, 30, 20], 20),  # the median
        ([10, 30, 20, 16 * 60], 20),  # over 15 minutes: the person left
        ([10, 16 * 60, 30], None),  # under 3 pairs left
        ([600, 600, 600] + [5] * 10, 5),  # only the last 10
    ],
)
def test_answer_time_is_the_median_of_recent_pairs(root, gaps, want):
    _timed(root, gaps)
    det = dashboard.build_data(Vault(root), now=NOW)["details"]["two-pointers"]
    assert det.get("answer_secs") == want


def test_answer_time_is_display_only(root):
    """The same answers given in 5 s or 14 minutes fold to the same states."""
    slow, fast = root.parent / "slow", root.parent / "fast"
    shutil.copytree(root, slow)
    shutil.copytree(root, fast)
    _timed(slow, [14 * 60] * 4)
    _timed(fast, [5] * 4)
    fold = [
        levels.fold(EventLog(Vault(r)).iter_events(), "2026-11-13")[0]["two-pointers"]
        for r in (slow, fast)
    ]
    assert fold[0].attempts == fold[1].attempts == 6  # the fixture's 2 and 4 here
    assert {**vars(fold[0]), "last_seen": None} == {**vars(fold[1]), "last_seen": None}


def test_a_hand_edited_stamp_skips_its_gap_not_the_dashboard(root):
    _timed(root, [10, 30, 20, 40])
    f = sorted((root / "events").glob("*/*/cli.jsonl"))[-1]
    rows = [json.loads(x) for x in f.read_text("utf-8").splitlines()]
    # the newest grade (its gap 40 s) gets a stamp no parser reads
    max((r for r in rows if r.get("kind") == "grade" and r.get("ref")), key=lambda r: r["ts"])[
        "ts"
    ] = "yesterday-ish"
    f.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    det = dashboard.build_data(Vault(root), now=NOW)["details"]["two-pointers"]
    assert det.get("answer_secs") == 20


# Mind Mirror: chains of replaced lines and decisions in you.changes
MARKED_UP = (
    "Reads [the docs](https://example.com/x) ![shot](http://example.com/i.png) "
    "<b>first</b> (confirmed 2026-05-02) (until 2026-07-01) ^c-fffff"
)


def _changed(root) -> dict:
    """me/preferences (a revised, a retired and a marked-up line), a line revised onto another
    page, a superseded decision chain, one replaced by a private decision, and private pages
    with chains of their own; {(kind, first version id): chain} and the chain order."""
    _note(
        root,
        "me",
        "preferences",
        {"id": '"preferences"'},
        "# Preferences\n\n## Tools\n- Uses uv (since 2026-09-03) ^c-bbbbb\n\n## Past\n"
        "- Uses Pipenv (until 2026-09-03 → ^c-bbbbb) ^c-aaaaa\n"
        "- Drinks coffee (until 2026-10-01) ^c-ccccc\n"
        f"- {MARKED_UP}\n",
    )
    _note(
        root,
        "me",
        "goals",
        {"id": '"goals"'},
        "# Goals\n\n## Past\n- Wants to fly planes (until 2026-08-01 → ^c-ddddd) ^c-eeeee\n",
    )
    _note(
        root,
        "me",
        "setup",
        {"id": '"setup"'},
        "# Setup\n\n## Plans\n- Wants to build robots ^c-ddddd\n",
    )
    _note(
        root,
        "me",
        "personality",
        {"id": '"personality"', "private": "true"},
        "# Personality\n\n## Core\n- Secret new ^c-ggggg\n\n## Past\n"
        "- Secret old (until 2026-09-01 → ^c-ggggg) ^c-hhhhh\n",
    )
    _note(
        root,
        "decisions",
        "db-sqlite",
        {"kind": "decision", "title": '"Use SQLite"', "status": "superseded", "date": "2026-05-01"},
        "x\n",
    )
    _note(
        root,
        "decisions",
        "db-postgres",
        {"kind": "decision", "title": '"Use Postgres"', "status": "accepted", "date": "2026-08-20"},
        "Replaces [[db-sqlite]].\n",
    )
    _note(
        root,
        "decisions",
        "secret-old",
        {
            "kind": "decision",
            "title": '"Secret old plan"',
            "status": "superseded",
            "date": "2026-04-01",
            "private": "true",
        },
        "x\n",
    )
    _note(
        root,
        "decisions",
        "cache-redis",
        {
            "kind": "decision",
            "title": '"Cache in Redis"',
            "status": "superseded",
            "date": "2026-03-01",
        },
        "x\n",
    )
    _note(
        root,
        "decisions",
        "secret-cache",
        {
            "kind": "decision",
            "title": '"Secret cache"',
            "status": "accepted",
            "date": "2026-06-01",
            "private": "true",
        },
        "Replaces [[cache-redis]].\n",
    )
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        now=datetime(2026, 6, 12, 8, 0, tzinfo=UTC),
        fields={"payload": {"change": {"kind": "me", "id": "preferences", "claim": "c-aaaaa"}}},
    )
    got = dashboard.build_data(Vault(root), now=NOW)["you"]["changes"]
    return {(c["kind"], c["versions"][0]["id"]): c for c in got}


def test_a_revised_line_is_a_two_version_chain(root):
    assert _changed(root)[("line", "c-aaaaa")] == {
        "kind": "line",
        "page": "preferences",
        "versions": [
            {
                "id": "c-aaaaa",
                "page": "preferences",
                "text": "Uses Pipenv",
                "from": "2026-06-12",
                "until": "2026-09-03",
                "open_start": False,
                "status": "past",
            },  # from its event
            {
                "id": "c-bbbbb",
                "page": "preferences",
                "text": "Uses uv",
                "from": "2026-09-03",
                "until": None,
                "open_start": False,
                "status": "live",
            },
        ],
    }  # from its (since …)


def test_a_retired_line_with_no_start_starts_at_its_pages_first_day(root):
    # no since and no event: the page's earliest known day (the event that wrote c-aaaaa)
    assert _changed(root)[("line", "c-ccccc")]["versions"] == [
        {
            "id": "c-ccccc",
            "page": "preferences",
            "text": "Drinks coffee",
            "from": "2026-06-12",
            "until": "2026-10-01",
            "open_start": True,
            "status": "retired",
        }
    ]


def test_a_chain_spans_two_pages(root):
    c = _changed(root)[("line", "c-eeeee")]
    assert c["page"] == "setup"
    assert [
        (v["page"], v["text"], v["from"], v["until"], v["status"], v["open_start"])
        for v in c["versions"]
    ] == [
        ("goals", "Wants to fly planes", "2026-08-01", "2026-08-01", "past", True),
        ("setup", "Wants to build robots", "2026-08-01", None, "live", False),
    ]  # the one before


def test_a_superseded_decision_chain(root):
    got = _changed(root)
    assert got[("decision", "db-sqlite")] == {
        "kind": "decision",
        "page": "db-postgres",
        "versions": [
            {
                "id": "db-sqlite",
                "page": "db-sqlite",
                "text": "Use SQLite",
                "from": "2026-05-01",
                "until": "2026-08-20",
                "open_start": False,
                "status": "past",
            },
            {
                "id": "db-postgres",
                "page": "db-postgres",
                "text": "Use Postgres",
                "from": "2026-08-20",
                "until": None,
                "open_start": False,
                "status": "live",
            },
        ],
    }
    # replaced by a private decision: it ends, retired, and the private one never shows
    (redis,) = got[("decision", "cache-redis")]["versions"]
    assert redis["status"] == "retired" and redis["until"] >= "2026-03-01"


def test_private_pages_never_show_in_changes(root):
    got = _changed(root)
    text = json.dumps(list(got.values()))
    for bad in ("Secret", "c-ggggg", "c-hhhhh", "secret-old", "secret-cache", "personality"):
        assert bad not in text, bad
    order = list(got)  # newest change first
    assert (
        order.index(("line", "c-ccccc"))
        < order.index(("line", "c-aaaaa"))
        < order.index(("line", "c-eeeee"))
        < order.index(("line", "c-fffff"))
    )
    assert ("line", "c-ddddd") not in got  # a live line nothing replaced is no change


def test_change_text_is_plain_without_ids_or_stamps(root):
    (v,) = _changed(root)[("line", "c-fffff")]["versions"]
    assert v["text"] == "Reads the docs first"
    assert v["until"] == "2026-07-01" and v["status"] == "retired"


def test_an_undated_decision_starts_open_on_its_file_day(root):
    _note(
        root,
        "decisions",
        "ui-tk",
        {"kind": "decision", "title": '"Use Tk"', "status": "superseded"},
        "x\n",
    )
    _note(
        root,
        "decisions",
        "ui-web",
        {
            "kind": "decision",
            "title": '"Use a web page"',
            "status": "accepted",
            "date": "2099-01-01",
        },
        "Replaces [[ui-tk]].\n",
    )
    (c,) = dashboard.build_data(Vault(root), now=NOW)["you"]["changes"]
    tk, web = c["versions"]
    file_day = dashboard._file_day(Vault(root).read("decision", "ui-tk"))
    assert tk["open_start"] and tk["from"] == file_day and tk["until"] == "2099-01-01"
    assert not web["open_start"] and web["status"] == "live"


def test_no_changes_on_a_vault_without_history(root):
    assert dashboard.build_data(Vault(root), now=NOW)["you"]["changes"] == []


def test_the_dash_snapshot_names_its_script_and_style_by_hash_and_allows_nothing_inline():
    html = dashboard.render_dash_snapshot({"pages": [], "note": "</script><b>x</b> http://x"})
    csp, js, css = _dash_parts(html)
    sha = lambda t: (  # noqa: E731
        "'sha256-" + base64.b64encode(hashlib.sha256(t.encode()).digest()).decode() + "'"
    )
    assert csp == (
        f"default-src 'none'; script-src {sha(js)}; style-src {sha(css)}; img-src data:; font-src "
        f"data:; base-uri 'none'; form-action 'none'"
    )
    assert "unsafe" not in csp and "{{" not in html
    shell = html.replace(js, "")
    assert (
        shell.count("<script") == 3
        and shell.count("<style") == 1
        and '<link rel="stylesheet"' not in shell
    )
    assert re.search(r"<script\b[^>]*\bsrc=", shell) is None
    built = (ASSETS / "web" / "dash.js").read_text(encoding="utf-8")
    assert js == built.replace("</script", "<\\/script").replace("<!--", "<\\!--")
    data = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.DOTALL)[
        1
    ]
    assert "<" not in data and "http://" not in data  # no way out of the data block
    assert json.loads(data) == {"pages": [], "note": "</script><b>x</b> http://x"}


def test_the_dash_snapshot_inlines_only_the_fonts_its_text_needs():
    face = lambda data: _fonts_in(_dash_parts(dashboard.render_dash_snapshot(data))[2])  # noqa: E731
    latin = ["Mona Sans|data", "Mona Sans|data"]
    assert (
        face({"pages": [{"title": "Plain English"}]}) == latin
    )  # the Latin files always, nothing else
    assert face({"pages": [{"title": "संख्या सिद्धांत"}]}) == [*latin, "Anek Devanagari|data"]
    assert face({"pages": [{"title": "ഗണിതം"}]}) == [*latin, "Anek Malayalam|data"]
    assert face({"pages": [{"title": "संख्या"}, {"title": "ഗണിതം"}]}) == [
        *latin,
        "Anek Devanagari|data",
        "Anek Malayalam|data",
    ]
    # the character is checked on the JSON text before escaping: U+0900 and U+097F edges count, U+0980 does not  # noqa: E501
    assert face({"t": "\u0900"}) == [*latin, "Anek Devanagari|data"] and face({"t": "\u097f"}) == [
        *latin,
        "Anek Devanagari|data",
    ]
    assert (
        face({"t": "\u0980"}) == latin
        and face({"t": "\u0d00"}) == [*latin, "Anek Malayalam|data"]
        and face({"t": "\u0d80"}) == latin
    )
    for data in ({"pages": []}, {"pages": [{"title": "संख्या ഗണിതം"}]}):
        css = _dash_parts(dashboard.render_dash_snapshot(data))[2]
        assert (
            not re.search(r"url\((?!data:)", css) and "./fonts/" not in css
        )  # no url left that is not data:


# Two budgets, each raised only with a reason in the commit that raises it: the dashboard's code
# (dash.js and dash.css as embedded, fonts left out) and the whole snapshot of an empty home with
# the two Latin Mona Sans files as base64. A failure names the sizes.
# CODE_CAP: strings +9,200 B (15 Dec); room for langOf and Indic type; the Galaxy view switch
# +9,800 B (1,027,217 measured); the Galaxy's look (haze and rings, suns, comets, belt, halo)
# +6,400 B (1,038,839 measured); the Brain view's dust, rays, callouts, hover card and Memory lens
# +5,030 B (1,044,105 measured); the stage title, hover tag, full view and phone toolbar
# +9,504 B (1,053,609 measured); the night look's engine (crisp dust, squares, rays, callouts,
# motes, haze) merged with that chrome +14,620 B (1,068,229 measured); the sky (solar altitude,
# four layers, inline noise), the glass tiers and the new tokens +9,900 B (1,078,113 measured,
# cap 0.5 % above); the mascot's six states and the sound engine (Web Audio, no files)
# +8,200 B (1,086,288 measured, cap 0.5 % above); the lively mascot (idle breath, blink, glance,
# fidget, tap reactions; owner 20 Dec) +13,800 B (1,100,123 measured, cap 0.5 % above); the v4
# sweep (21 Dec) deleted the paper-look pages, the old Library, You and Ideas tabs and the unused
# CSS: down to 805,635 measured, cap 0.5 % above (the new Brain, Study and Home pages are in);
# the 3D brain
# and galaxy back on the Brain page (g7, 21 Dec: the engine is bundled again) +161,421 B (967,056
# measured, cap 0.5 % above); the student bento, Your subjects and Studying now (st5, 21 Dec)
# +6,685 B (973,741 measured, cap 0.5 % above); the 0.12 review fixes (21 Dec: the Brain's
# full view, Memory lens and Look quality, Home and Needs you keys, the shell's pill and lock,
# Study's chips, Chat and the palettes) +17,949 B (991,690 measured, cap 0.5 % above).
# P5 (21 Dec, Study by learning path, no kit Row) +13,493 B (1,005,183 measured, cap +2 KB).
# SNAPSHOT_CAP likewise: 1,197,753 measured; with P5 1,211,246 (+2 KB).
# G5 (in-app review) +7,335 B: 1,012,518 code, 1,218,581 snapshot (cap +2 KB).
# SW1 (new-path form) +5,473 B: 1,017,991 code, 1,224,054 snapshot (caps +2 KB);
# its Hindi snapshot 1,609,283.
# Coursework (21 Dec): +3,369 B, 1,015,887 code, 1,221,950 snapshot (cap +2 KB).
# W4 merged (form + coursework + study time): 1,021,084 code, 1,227,147 snapshot (caps +2 KB).
# G4 (timed paper, 21 Dec): +7,833 B, 1,028,917 code, 1,234,980 snapshot (caps +2 KB);
# its Hindi snapshot 1,623,613.
# audit fixes merged (21 Dec, au1-au6 + scrollbar rules): code 1,032,954,
# snapshot 1,239,017 measured, caps +2 KB.
# W2-5 placement prep (22 Dec: merged companies, one stage chip, grouped list): code
# 1,036,213, snapshot 1,242,276 measured, caps +2 KB.
# pbtn + ptitle (22 Dec: one button system; display titles, palette index): code 1,045,483,
# snapshot 1,251,546 measured, caps +2 KB.
# pframe (22 Dec: the frame; theme control, lens, fold, back link, scroll memory): code 1,052,192,
# snapshot 1,258,255 measured (up from 1,045,483 and 1,251,546), caps +2 KB.
# pflows + phome + pframe (22 Dec): code 1,080,936, snapshot 1,286,999,
# Hindi 1,677,484 measured at merge, caps +2 KB.
# + ppages (22 Dec): code 1,081,106, snapshot 1,287,169,
# Hindi 1,677,654 measured at merge, caps +2 KB.
# + pkit (22 Dec): code 1,090,633, snapshot 1,296,696,
# Hindi 1,687,087 measured at merge, caps +2 KB.
# + pmotion (22 Dec): code 1,097,119, snapshot 1,303,182,
# Hindi 1,693,573 measured at merge, caps +2 KB.
# pfixb (22 Dec: no title serif, the Brain bar and key, soft stars): code 1,098,109,
# snapshot 1,274,645, Hindi 1,665,325 measured, caps +2 KB.
# wave C merge (pfixa+pfixb+pfixc): code 1,101,384, snapshot 1,277,920,
# Hindi 1,668,600 measured at merge, caps +2 KB.
# pfixd (23 Dec: Tip for the native titles, privacy pill glass): code 1,101,692, snapshot 1,278,228,
# Hindi 1,668,908 measured, caps +2 KB.
# pread (23 Dec: the floating reader, Ask about this page): code 1,102,677, snapshot 1,279,213,
# Hindi 1,669,986 measured, caps +2 KB.
# after the wave E merges: code 1,102,707, snapshot 1,279,243,
# Hindi 1,670,016 measured at merge, caps +2 KB.
# after the pwash merge: code 1,105,550, snapshot 1,282,086,
# Hindi 1,672,859 measured at merge, caps +2 KB.
# after the pset merge: code 1,105,606, snapshot 1,282,142,
# Hindi 1,672,915 measured at merge, caps +2 KB.
# after the pe5 merge: code 1,106,053, snapshot 1,282,589,
# Hindi 1,673,362 measured at merge, caps +2 KB.
# pfin merge: code 1,106,314, snapshot 1,282,850,
# Hindi 1,673,780 measured at merge, caps +2 KB.
# pmo merge: code 1,110,831, snapshot 1,287,367,
# Hindi 1,678,297 measured at merge, caps +2 KB.
# pcap merge: code 1,111,371, snapshot 1,287,907,
# Hindi 1,678,837 measured at merge, caps +2 KB.
# grew fix: code 1,111,433, snapshot 1,287,969,
# Hindi 1,678,899 measured at merge, caps +2 KB.
# static fixes: code 1,107,134, snapshot 1,283,670,
# Hindi 1,674,592 measured at merge, caps +2 KB.
# ppriv merge: code 1,107,134, snapshot 1,283,670,
# Hindi 1,674,592 measured at merge, caps +2 KB.
# prev merge: code 1,107,507, snapshot 1,284,043,
# Hindi 1,675,011 measured at merge, caps +2 KB.
# prest merge: code 1,108,219, snapshot 1,284,755,
# Hindi 1,675,723 measured at merge, caps +2 KB.
# pfcx merge: code 1,108,714, snapshot 1,285,250,
# Hindi 1,676,218 measured at merge, caps +2 KB.
# pind merge: code 1,109,464, snapshot 1,286,000,
# Hindi 1,677,036 measured at merge, caps +2 KB.
# g5home (23 Dec: People by who your notes name, hide, one digest):
# code 1,113,773, snapshot 1,290,309,
# Hindi 1,681,970 measured at merge, caps +2 KB.
# g6motion (23 Dec: palette grows out of the sidebar pill): code 1,115,363, snapshot 1,291,899,
# Hindi 1,683,560 measured at merge, caps +2 KB.
# g1brain (23 Dec: Brain header one line, readable Look menu): code 1,120,838, snapshot 1,297,374,
# Hindi 1,689,035 measured at merge, caps +2 KB.
# g2look (23 Dec: Appearance options, Brain look): code 1,134,531, snapshot 1,311,067,
# Hindi 1,702,728 measured at merge, caps +2 KB.
# pleft (23 Dec: reader above the dock, switch tap area): code 1,134,643, snapshot 1,311,179,
# Hindi 1,702,840 measured at merge, caps +2 KB.
# hdue (23 Dec: Start review runs the review in a dialog, due rows are buttons, done/idle states):
# code 1,141,527, snapshot 1,318,063,
# Hindi 1,710,485 measured, caps +2 KB.
# Home pass 2 (23 Dec: hdue + hgrid): code 1,144,072, snapshot 1,320,608,
# Hindi 1,711,937 measured at merge, caps +2 KB.
# noember (23 Dec: Brain back to Spectrum, squares by default): code 1,142,753, snapshot 1,319,289,
# Hindi 1,710,618 measured at merge, caps +2 KB.
# e6tok merge: code 1,142,458, snapshot 1,318,994,
# Hindi 1,710,323 measured at merge, caps +2 KB.
# kfix merge: code 1,143,034, snapshot 1,319,570,
# Hindi 1,710,899 measured at merge, caps +2 KB.
# sfix: code 1,143,186, snapshot 1,319,722,
# Hindi 1,711,051 measured at merge, caps +2 KB.
# stfix: code 1,143,077, snapshot 1,319,613,
# Hindi 1,710,589 measured at merge, caps +2 KB.
# frfix: code 1,144,894, snapshot 1,321,430,
# Hindi 1,712,456 measured at merge, caps +2 KB.
# wave: code 1,144,894, snapshot 1,321,430,
# Hindi 1,712,456 measured at merge, caps +2 KB.
# hfix3: code 1,152,905, snapshot 1,329,441,
# Hindi 1,720,892 measured at merge, caps +2 KB.
# mastery (24 Dec, the spot-check card, Practiced label): code 1,155,093, Hindi 1,723,680 measured,
# caps +2 KB.
# P1-04 (24 Dec, Study's Reality check tile): code 1,159,472 measured, cap +2 KB.
# Wave Z (25 Dec: Home dock clip + prep button, Silo Diff, first-asks poll, tidy cards, Roll
# stagger, their strings): code 1,162,420 measured, cap +2 KB.
# P1-14 (25 Dec, Brain rails, the Slice and hide menu, AI-read rings; +8.3 KB code, +3.1 KB css,
# with their strings): code 1,173,864 measured, cap +2 KB.
# uib (25 Dec, the Brain's Look menu, control rail and galaxy extras, with the merged sky pin):
# code 1,195,3xx, snapshot 1,371,751, Hindi 1,764,516 measured, caps +2 KB.
# w22d (25 Dec: cold launch, tooltip warm-up, tile edge sweep): code 1,206,801 measured,
# snapshot 1,383,337, Hindi 1,777,604 (+2,944 B in each, no new strings), caps +2 KB.
# gemini wave (26 Dec: wrong words, Needs Undo, update confirm, glass tints, CSS batch,
# welcome, brain frame):
# 1,227,677 measured, cap +2 KB.
# 27 Dec UI rows and the int2 merge: 1,235,327 measured, cap +2 KB.
# 30 Dec RC fixes (Start review hint, Study paths lobe, welcome lead, friendly errors): 1,237,524
# measured, cap +2 KB.
# 31 Dec the unsure list on the Study tab (issue #15; its control, tile, store and nine strings):
# 1,239,845 measured, cap +1 KB.
CODE_CAP = 1_240_900
# P1-04: snapshot 1,336,008 measured, cap +2 KB.
# Wave Z: snapshot 1,338,956 measured, cap +2 KB.
# P1-14: snapshot 1,350,400 measured, cap +2 KB.
# gemini wave (26 Dec: wrong words, Needs Undo, update confirm, glass tints, CSS batch,
# welcome, brain frame):
# 1,404,213 measured, cap +2 KB.
# 27 Dec UI rows and the int2 merge: 1,411,863 measured, cap +2 KB.
# 30 Dec RC fixes: snapshot 1,414,097 measured, cap +2 KB.
# 31 Dec the unsure list on the Study tab (issue #15): 1,416,418 measured, cap +1 KB.
SNAPSHOT_CAP = 1_417_400


def test_the_dash_snapshot_stays_within_its_two_size_budgets():
    html = dashboard.render_dash_snapshot({"pages": []})
    _, js, css = _dash_parts(html)
    bare = re.sub(r"url\(data:font/woff2;base64,[^)]*\)", "url()", css)
    code, whole = len(js.encode()) + len(bare.encode()), len(html.encode())
    assert code <= CODE_CAP, f"dash.js + dash.css are {code} bytes, over the {CODE_CAP} budget"
    assert whole <= SNAPSHOT_CAP, f"the snapshot is {whole} bytes, over the {SNAPSHOT_CAP} budget"


# a Hindi snapshot of an empty home (the Devanagari face inlined, about 344 KB, plus the dash
# share of the string table: `@meta` only until the Hindi drafts land). Measured 1,525,058 bytes
# at, +5%; the translation slice raises it once with the table's measured size.
# +5,186 B of dash Hindi strings (1,607,186 measured).
# The Galaxy view switch: +9,800 B of dash code (1,616,989 measured); the Galaxy's look +6,400 B
# (1,629,794); the Brain view's sharpening and its Hindi strings +6,300 B (1,636,235 measured);
# the title serif (inlined, +29,500 B) and the full view's strings and code (1,676,831 measured);
# the night look's engine merged (1,691,451 measured); the sky and the glass tiers (1,701,335
# measured); the lively mascot (1,723,416 measured, cap 0.5 % above); the v4 sweep (21 Dec) and the
# Hindi drafts of its new strings: 1,389,313 measured, cap 0.5 % above; the engine back (g7):
# 1,552,153
# measured, cap 0.5 % above; the student bento and subjects with their Hindi strings (st5):
# 1,559,999 measured, cap 0.5 % above; the 0.12 review fixes with their Hindi strings: 1,580,045
# measured, cap 0.5 % above.
# P5 (21 Dec, Study by learning path) with its Hindi strings: 1,595,096 measured, cap +2 KB.
# G5 (the in-app review) with its Hindi strings: +8,077 B, 1,603,173 measured, cap +2 KB.
# P8 (21 Dec, study time and streak), Hindi strings too: +1,287 B, 1,605,868 measured, cap +2 KB.
# Coursework with its Hindi strings: +4,381 B, 1,607,554 measured, cap +2 KB.
# W4 merged, Hindi: 1,613,583 measured, cap +2 KB.
# audit fixes merged (21 Dec: au1-au6), Hindi: 1,628,331 measured, cap +2 KB.
# W2-5 placement prep, Hindi: 1,632,129 measured, cap +2 KB.
# pbtn + ptitle (22 Dec), Hindi: 1,642,016 measured, cap +2 KB.
# pframe (22 Dec): 1,648,784 measured, cap +2 KB.
# pread (23 Dec): 1,669,986 measured, cap +2 KB.
# mastery (24 Dec): 1,723,680 measured, cap +2 KB.
# P1-04 (24 Dec, Reality check tile): 1,729,039 measured, cap +2 KB.
# Wave Z (25 Dec): 1,732,560 measured, cap +2 KB.
# P1-14 (25 Dec, rails and the slice menu, their Hindi strings): 1,745,781 measured, cap +2 KB.
# gemini wave (26 Dec: wrong words, Needs Undo, update confirm, glass tints, CSS batch,
# welcome, brain frame):
# 1,802,763 measured, cap +2 KB.
# 27 Dec UI rows and their Hindi terms (int2 merge): 1,812,940 measured, cap +2 KB.
# 30 Dec RC fixes and their Hindi strings: 1,815,437 measured, cap +2 KB.
# 31 Dec the unsure list on the Study tab (issue #15) and its Hindi strings: 1,818,432 measured,
# cap +1 KB.
HI_SNAPSHOT_CAP = 1_819_400


def test_a_hindi_snapshot_stays_within_its_size_budget(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    whole = len(dashboard.render_dash_snapshot({"pages": []}).encode())
    assert whole <= HI_SNAPSHOT_CAP, f"the Hindi snapshot is {whole} bytes, over {HI_SNAPSHOT_CAP}"


def test_a_url_the_snapshot_cannot_inline_is_an_error_and_a_dropped_face_leaves_none(monkeypatch):
    with pytest.raises(ValueError, match="cannot inline"):
        dashboard._inline_fonts("a{background:url(http://x/y.png)}")
    with pytest.raises(ValueError, match="cannot inline"):
        dashboard._inline_fonts("@font-face{src:url(./fonts/../next.js)}")
    gone = "@font-face{font-family:D;src:url(./fonts/anek-devanagari-x.woff2)}.k{color:red}"
    assert dashboard._inline_fonts(gone, "plain") == ".k{color:red}"
