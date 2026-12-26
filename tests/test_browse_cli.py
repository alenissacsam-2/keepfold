"""The browse brain, part 3: `keepfold browse` on the command line (scan, import, status, self-
test, dry run, interrupts), the Google Takeout import, and the idle-time readers."""
# ruff: noqa: F811  (the helper module's fixtures are taken as arguments)

import json
import re
import shutil
import sqlite3
from dataclasses import replace
from datetime import UTC

import pytest
from _browse_helpers import (  # noqa: F401  (fixtures, taken as arguments)
    Embed,
    FakeRunner,
    S,
    _digest,
    browsers,
    chromium,
    files,
    kept,
    m,
    run_import,
    vault,
    visible_files,
)
from conftest import git, windows_browsers
from typer.testing import CliRunner

from keepfold import events
from keepfold.browse import (
    Settings,
    build,
    privacy,
    sources,
)
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault

# ---- the CLI ------------------------------------------------------------------------------


def cli(*args):
    return CliRunner().invoke(app, list(args))


@pytest.fixture
def machine(browsers, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(browsers[0]))
    monkeypatch.setenv("APPDATA", str(browsers[1]))
    windows_browsers(monkeypatch)
    return browsers


def test_cli_scan_prints_counts_and_no_text(machine):
    out = cli("browse", "scan")
    assert out.exit_code == 0, out.output
    assert "settings: not saved adult; hidden from Claude adult, health" in out.output
    assert "chrome/Default: 16 visits, 1 searches" in out.output
    for bad in ("MARKER", "lichess", "http", "Chess"):
        assert bad not in out.output
    assert cli("browse", "scan", "--browser", "opera").exit_code == 1


def test_cli_import_status_and_llm_status(vault, machine, monkeypatch):
    from keepfold import localllm

    def no_probe(config=None):
        raise AssertionError("import probed a runner without localllm.enabled")

    monkeypatch.setattr(localllm, "find", no_probe)  # not enabled, so never asked
    out = cli("browse", "import", "--vault", str(vault))
    assert out.exit_code == 0, out.output
    assert "days written: 2 private pages" in out.output and "MARKER" not in out.output
    assert "visible to Claude: no — only private pages written" in out.output
    # no embedder, so no hub: everything is private
    assert (vault / "browse" / "private" / "browse-private-2026-11-09.md").is_file()
    assert "keepfold: cli browse import" in git(vault, "log", "-1", "--format=%s")
    st = cli("browse", "status", "--vault", str(vault)).output
    assert "chrome/Default: up to 2026-11-1" in st and "local LLM: none" in st
    assert cli("browse", "import", "--since", "11/10", "--vault", str(vault)).exit_code == 1
    monkeypatch.setattr(localllm, "find", lambda config=None, **_: None)
    out = cli("llm", "status")
    assert "ollama pull qwen3.5:2b" in out.output
    monkeypatch.setattr(localllm, "find", lambda config=None, **_: FakeRunner())
    monkeypatch.setattr(FakeRunner, "ping", lambda *a, **k: 0.25, raising=False)
    out = cli("llm", "status").output
    assert "found: fake qwen3:4b at 127.0.0.1:11434" in out
    assert "latency (1 token): 0.25 s" in out
    assert "localllm: {enabled: true}" in out


def test_h3_cli_import_uses_the_runner_only_when_enabled(vault, machine, monkeypatch, home):
    from keepfold import localllm

    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        "localllm:\n  enabled: true\n", encoding="utf-8"
    )
    used = []
    monkeypatch.setattr(localllm, "find", lambda config=None, **_: used.append(1) or FakeRunner())
    assert cli("browse", "import", "--vault", str(vault)).exit_code == 0
    assert used == [1]
    out = cli("llm", "status").output
    assert "enabled: true" not in out


# ---- self-checks and a sturdier import (owner can't run it blind) -------------------------


def test_selftest_passes_on_synthetic_data_only(machine, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    before = {p: _digest(p) for p in tmp_path.rglob("*") if p.is_file()}
    out = cli("browse", "selftest")
    assert out.exit_code == 0, out.output
    assert out.output.count("PASS  ") == 11 and "FAIL" not in out.output
    assert "PASS: all 11 checks passed" in out.output
    # the fixture's "real" browsers were never read or changed, and the temp folder is gone
    assert {p: _digest(p) for p in tmp_path.rglob("*") if p.is_file()} == before
    assert list((tmp_path / "tmp").iterdir()) == []


def test_selftest_fails_loudly(monkeypatch):
    def broken(self):
        raise sqlite3.DatabaseError("x")

    monkeypatch.setattr(sources.Since, "__enter__", broken)
    out = cli("browse", "selftest")
    assert out.exit_code == 1
    assert "FAIL  scan reads every source" in out.output and "checks failed" in out.output


def test_cli_scan_says_comet_range_and_next_step(machine):
    out = cli("browse", "scan").output
    assert "Comet found: no" in out and "date range: 2026-11-09 to 2026-11-10" in out
    assert "next: `keepfold browse selftest`" in out
    ud = machine[0] / "Perplexity" / "Comet" / "User Data" / "Default" / "History"
    chromium(ud, [(m(0), "https://chess.com/learn", "Chess lessons")])
    assert "Comet found: yes" in cli("browse", "scan").output


def test_cli_scan_and_import_with_no_browsers(vault, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "none"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "none"))
    assert "no browser history found" in cli("browse", "scan").output
    out = cli("browse", "import", "--vault", str(vault))
    assert out.exit_code == 0 and "no browser history found" in out.output


def test_cli_accepts_chromium_browser(vault, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "none"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "none"))
    out = cli("browse", "import", "--browser", "chromium", "--vault", str(vault))
    assert "invalid_argument" not in out.output and "no browser history found" in out.output
    assert "Chromium" in out.output and "snap" in out.output and "Flatpak" in out.output


def test_cli_import_without_a_vault():
    out = cli("browse", "import")
    assert out.exit_code == 1 and "No vault set" in out.output


def test_cli_import_progress_summary_and_model_hint(vault, machine):
    out = cli("browse", "import", "--vault", str(vault))
    assert out.exit_code == 0, out.output
    assert "chrome/Default: 16 visits read, 13 new" in out.output  # 3 dropped, never saved
    assert "firefox/ab12.default-release: 1 visits read, 1 new" in out.output
    assert "embedding model not downloaded" in out.output
    assert "To fix: keepfold model download" in out.output
    assert "dropped by the privacy filter 3" in out.output  # adult: skip by default
    assert "local model used: no; time taken" in out.output
    for bad in ("MARKER", "lichess", "http", "Chess"):
        assert bad not in out.output


def test_cli_import_dry_run_writes_nothing(vault, machine):
    before = files(vault)
    out = cli("browse", "import", "--dry-run", "--vault", str(vault))
    assert out.exit_code == 0, out.output
    assert "dry run, nothing written: would write 2 private and 0 public day pages" in out.output
    assert files(vault) == before
    assert not (vault / build.STATE).exists()


def test_a_dry_run_with_a_search_model_writes_nothing(vault, browsers):
    """The topic hubs embed their members' heads; a dry run must not save those vectors."""
    stamp = lambda: {  # noqa: E731
        p: (b, (vault / p).stat().st_mtime_ns)
        for p, b in files(vault).items()
        if not p.startswith(".keepfold/index.db")
    }
    before = stamp()
    r = run_import(vault, browsers, dry_run=True)
    assert r["dry_run"] and r["kept"]  # hubs were embedded and visits placed
    assert stamp() == before


def test_a_locked_source_is_reported_skipped_and_redone_next_time(
    vault, machine, monkeypatch, tmp_path
):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    real = shutil.copyfile

    def locked(src, dst, *a, **k):
        if "Edge" in str(src):
            raise PermissionError(13, "in use")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(sources.shutil, "copyfile", locked)
    out = cli("browse", "import", "--vault", str(vault))
    assert out.exit_code == 0, out.output
    assert "edge/Default: not read: could not copy its history file" in out.output
    assert "chrome/Default: 16 visits read" in out.output and "1 source(s) not read" in out.output
    state = build.load_state(Vault(vault))
    assert "edge/Default" not in state["sources"] and "chrome/Default" in state["sources"]
    assert list((tmp_path / "tmp").iterdir()) == []
    monkeypatch.setattr(sources.shutil, "copyfile", real)  # the browser closed
    rep = build.run(Vault(vault), sources.discover(*machine), S, tz=UTC)
    # the source kept no cursor, so it is read whole and its days are made again
    assert rep["days_from"] == "2026-11-09" and rep["visits_new"] == 1
    assert "edge/Default" in build.load_state(Vault(vault))["sources"]


def test_any_error_in_one_source_never_stops_the_others(vault, browsers):
    real = sources.Since.__enter__

    def odd(self):
        if self.src.browser == "edge":
            raise ValueError("odd file")
        return real(self)

    seen = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sources.Since, "__enter__", odd)
        rep = run_import(vault, browsers, progress=lambda *a: seen.append(a))
    assert rep["sources"] == 3 and rep["sources_failed"] == 1
    assert [a[0] for a in seen if a[3]] == ["edge/Default"]


def test_ctrl_c_leaves_whole_pages_no_state_and_no_temp_copy(vault, machine, monkeypatch, tmp_path):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    real, calls = build.write_day, []

    def interrupted(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(*a, **k)

    monkeypatch.setattr(build, "write_day", interrupted)
    out = cli("browse", "import", "--vault", str(vault))
    assert out.exit_code == 130 and "run the import again" in out.output
    assert not (vault / build.STATE).exists()
    assert list((tmp_path / "tmp").iterdir()) == []
    assert not list(vault.rglob("*.tmp"))
    page = vault / "browse" / "private" / "browse-private-2026-11-10.md"  # the newest first
    assert page.read_text(encoding="utf-8").startswith("---")
    # what was read is saved: the next run reads nothing again and makes the day left
    rep = build.run(Vault(vault), sources.discover(*machine), S, tz=UTC)
    assert rep.get("visits_new", 0) == 0 and rep["days_from"] == "2026-11-09"
    assert (vault / "browse" / "private" / "browse-private-2026-11-09.md").is_file()


def test_cli_status_shows_mode_and_last_read(vault, machine):
    assert "visible to Claude: no" in cli("browse", "status", "--vault", str(vault)).output
    cli("browse", "import", "--vault", str(vault))
    st = cli("browse", "status", "--vault", str(vault)).output
    assert re.search(r"chrome/Default: up to 2026-11-1\d \d\d:\d\d, last read 20\d\d-", st)


def test_q12_switching_visibility_off_voids_the_journal_lines_and_touches(vault, browsers):
    """Once browsing is hidden from Claude, its past journal lines and touches go too."""
    assert run_import(vault, browsers)["signals"] == 1
    rep = run_import(vault, browsers, visible=False)
    assert rep["browse_voided"] == 1
    live_touch = [
        e
        for e in events.live(EventLog(Vault(vault)).iter_events())
        if (e.get("key") or "").startswith("browse:touch:")
    ]
    assert live_touch == []
    journal = (vault / "journal" / "2026-11-10.md").read_text(encoding="utf-8")
    assert "Browsing: spent" not in journal and "## Log" in journal
    assert run_import(vault, browsers, visible=False).get("browse_voided", 0) == 0


# ---- Google Takeout activity (keepfold browse import --takeout) -------------------------------


@pytest.mark.parametrize(
    "sys_mins, text, want_hour",
    [
        (330, "Nov 17, 2026, 10:42:03 PM IST", 17),  # India: 22:42 - 5:30
        (60, "Jul 17, 2026, 10:42:03 PM IST", 21),  # Ireland in summer (Irish Standard Time)
        (120, "Nov 17, 2026, 10:42:03 PM IST", 20),  # Israel
        (-300, "Nov 17, 2026, 10:42:03 PM IST", 17),  # unrelated zone: the India default
        (480, "Nov 17, 2026, 10:42:03 PM CST", 14),  # China
        (-300, "Nov 17, 2026, 10:42:03 PM CST", 4),  # unrelated zone: US Central default
    ],
)
def test_takeout_ambiguous_zone_follows_the_system_offset(monkeypatch, sys_mins, text, want_hour):
    from keepfold.browse import takeout

    monkeypatch.setattr(takeout, "_system_offset", lambda naive: sys_mins)
    got = takeout.when(text)
    assert got is not None and got.hour == want_hour


def takeout_dir(tmp_path, rows):
    """A Takeout folder: My Activity/<product>/MyActivity.json, one per product."""
    by: dict[str, list] = {}
    for when, product, title, url in rows:
        by.setdefault(product, []).append(
            {
                "header": product,
                "title": title,
                "titleUrl": url,
                "time": when.isoformat(),
                "products": [product],
            }
        )
    root = tmp_path / "Takeout"
    for product, items in by.items():
        p = root / "My Activity" / product / "MyActivity.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps(items), encoding="utf-8")
    return root


TAKEOUT_ROWS = [
    (
        m(0, -5),
        "Search",
        "Searched for chess openings",
        "https://www.google.com/search?q=chess+openings",
    ),
    (m(5, -5), "YouTube", "Watched Chess endgame", "https://www.youtube.com/watch?v=abcdefghijk"),
    (m(10, -5), "Chrome", "Visited Sign in SIGNINTAKEOUT", "https://accounts.google.com/signin"),
    (
        m(15, -5),
        "Search",
        "Searched for porn adulttakeout",
        "https://www.google.com/search?q=porn+adulttakeout",
    ),
    (
        m(20, -5),
        "Chrome",
        "Visited ADULTTAKEOUT clip",
        "https://www.pornhub.com/view_video.php?viewkey=zz",
    ),
]


def test_takeout_rows_go_through_the_privacy_filter(vault, tmp_path):
    from keepfold.browse import takeout

    rows = takeout.records(takeout_dir(tmp_path, TAKEOUT_ROWS))
    s = Settings(adult="private", hidden_from_claude=("adult",), visible_to_claude=True)
    r = build.run(Vault(vault), [], s, embed=Embed(), tz=UTC, now=m(0, 2), takeout=rows)
    assert r["takeout"] == 5 and r["dropped"] == 1  # the sign-in page
    for p in visible_files(vault):
        low = p.read_text(encoding="utf-8").lower()
        assert "adulttakeout" not in low and "signintakeout" not in low, p
    hid = [
        p.read_text(encoding="utf-8").lower() for p in (vault / "browse" / "private").rglob("*.md")
    ]
    assert any("adulttakeout" in t for t in hid)  # kept, but only on the hidden side
    assert not any("signintakeout" in t for t in hid)
    # by default adult is never saved at all
    r2 = build.run(
        Vault(vault),
        [],
        replace(s, adult="skip", skip_categories=None, hidden_from_claude=()),
        embed=Embed(),
        tz=UTC,
        now=m(0, 2),
        takeout=rows,
    )
    assert r2["dropped"] == 3


def test_cli_import_takeout_keeps_only_what_the_browsers_do_not_hold(vault, machine, tmp_path):
    folder = takeout_dir(
        tmp_path,
        [
            (
                m(0, -5),
                "Search",
                "Searched for chess openings",
                "https://www.google.com/search?q=chess+openings",
            ),
            (
                m(45),
                "Search",
                "Searched for chess openings",  # the browser holds this one
                "https://www.google.com/search?q=chess+openings",
            ),
        ],
    )
    out = cli("browse", "import", "--takeout", str(folder), "--vault", str(vault))
    assert out.exit_code == 0, out.output
    assert "takeout: 2 activity rows read" in out.output
    assert "takeout: 1 rows used from days your browsers do not hold" in out.output
    assert "visits from 2026-11-02" in out.output  # the Monday before the takeout day
    bad = cli("browse", "import", "--takeout", str(tmp_path / "nothing"), "--vault", str(vault))
    assert bad.exit_code == 1


# ---- board 2 review fixes (docs/design/v6/board2) -------------------------------------------


def test_r2_8_takeout_is_cut_only_on_days_a_browser_holds(vault, tmp_path):
    from keepfold.browse import takeout

    local = tmp_path / "local"
    chromium(
        local / "Google" / "Chrome" / "User Data" / "Default" / "History",
        [(m(0), "https://lichess.org/study/abc", "Chess openings")],
    )
    # a second browser that still holds one old visit
    chromium(
        local / "Microsoft" / "Edge" / "User Data" / "Default" / "History",
        [(m(0, -30), "https://lichess.org/learn", "Chess basics")],
    )
    rows = takeout.records(
        takeout_dir(
            tmp_path,
            [
                (
                    m(0, -10),
                    "Search",
                    "Searched for chess gapday",
                    "https://www.google.com/search?q=chess+gapday",
                ),
                (
                    m(5),
                    "Search",
                    "Searched for chess heldday",
                    "https://www.google.com/search?q=chess+heldday",
                ),
            ],
        )
    )
    srcs = sources.discover(local, None)
    s = Settings(visible_to_claude=True)
    r = build.run(Vault(vault), srcs, s, embed=Embed(), tz=UTC, now=m(0, 2), takeout=rows)
    assert r["takeout"] == 1  # the day Chrome holds is cut, the day no browser holds is not
    gap = vault / "browse" / "private" / f"browse-private-{m(0, -10).date()}.md"
    assert "gapday" in gap.read_text(encoding="utf-8")
    assert not any(
        "heldday" in p.read_text(encoding="utf-8") for p in (vault / "browse").rglob("*.md")
    )
    # a later run without it, with new rules (every held day redone), keeps the Takeout-only day
    build.run(
        Vault(vault), srcs, replace(s, deny=("example.com",)), embed=Embed(), tz=UTC, now=m(0, 3)
    )
    assert "gapday" in gap.read_text(encoding="utf-8")
    from keepfold.browse import sites

    assert str(m(0, -10).date()) in sites.load_days(Vault(vault))[0]


def test_s2_a_takeout_import_reads_only_the_chosen_browsers(vault, browsers, tmp_path, monkeypatch):
    """Without an explicit browser, the CLI and the app read only `browse.browsers`.
    An explicit --browser wins, with --takeout too: build.run reads what it is given."""
    from types import SimpleNamespace

    from keepfold import cli
    from keepfold.app import actions
    from keepfold.browse import takeout

    tk = takeout_dir(tmp_path, TAKEOUT_ROWS[:1])
    rows = takeout.records(tk)
    srcs = sources.discover(*browsers)
    assert {s.browser for s in srcs} >= {"chrome", "edge", "firefox"}
    monkeypatch.setattr(sources, "discover", lambda *a, **k: srcs)
    monkeypatch.setattr("keepfold.taint.config", lambda: {"browse": {"browsers": ["firefox"]}})
    assert {s.browser for s in cli._browse_sources(None, None)} == {"firefox"}
    assert {s.browser for s in cli._browse_sources("edge", None)} == {"edge"}
    got = []
    monkeypatch.setattr(
        actions, "history_import", lambda job, root, keys, takeout=None: got.append(keys) or {}
    )
    actions.import_run(SimpleNamespace(say=lambda m: None), "google-activity", tk, vault)
    assert got == [{"firefox/ab12.default-release"}]
    s = Settings(browsers=("firefox",))
    edge = [x for x in srcs if x.browser == "edge"]
    r = build.run(Vault(vault), edge, s, embed=Embed(), tz=UTC, now=m(0, 2), takeout=rows)
    state = json.loads((vault / build.STATE).read_text(encoding="utf-8"))
    assert r["sources"] == 1 and list(state["sources"]) == ["edge/Default"]


def test_an_explicit_profile_is_read_even_when_unticked(tmp_path, monkeypatch):
    """`keepfold browse import --profile X` is the user's choice: X is read even when unticked
    (browse.skip_profiles), but only from the browsers `browse.browsers` allows, unless
    --browser names one."""
    from keepfold import cli

    found = [sources.Source("chrome", p, tmp_path / p) for p in ("Default", "Work")]
    monkeypatch.setattr(sources, "discover", lambda *a, **k: found)
    cfg = {"browse": {"browsers": ["chrome"], "skip_profiles": ["chrome/Work"]}}
    monkeypatch.setattr("keepfold.taint.config", lambda: cfg)
    assert [s.key for s in cli._browse_sources(None, None)] == ["chrome/Default"]
    assert [s.key for s in cli._browse_sources(None, "work")] == ["chrome/Work"]
    found.append(sources.Source("comet", "Default", tmp_path / "c"))
    cfg["browse"].update(browsers=[], skip_profiles=["chrome/Work", "comet/Default"])
    assert [s.key for s in cli._browse_sources(None, "default")] == ["chrome/Default"]
    cfg["browse"]["skip_profiles"] = ["chrome/Default", "comet/Default"]
    assert cli._browse_sources(None, "default") == []  # two unticked: the name is not one
    cfg["browse"]["browsers"] = ["firefox"]
    assert cli._browse_sources(None, "work") == []  # browse.browsers still holds
    assert [s.key for s in cli._browse_sources("chrome", "work")] == ["chrome/Work"]


@pytest.mark.parametrize(
    "url,host",
    [
        ("https://bücher.de/katalog", "xn--bcher-kva.de"),
        ("https://МОСКВА.рф/news", "xn--80adxhks.xn--p1ai"),
    ],
)
def test_idn_hosts_are_kept_as_punycode_and_still_filtered(url, host):
    assert privacy.drop_reason(url) is None
    k = kept(url)
    assert k is not None and k.host == host and k.url.startswith(f"https://{host}/")
    assert kept(url, settings=Settings(deny=(host,))) is None
    # the category rules still read the host in its own script
    for adult in ("https://xvideosü.com/x", "https://सेक्स.com/x"):
        assert privacy.judge(adult, "t", settings=S).category == "adult"
    assert privacy.drop_reason("https://" + "ü" * 70 + ".de/") == "scheme"  # not encodable


# idle detection off Windows (titles._query is replaced: never a real ioreg or gdbus)
IOREG = '    | |   "HIDIdleTime" = 125000000000\n'


def test_parse_ioreg():
    from keepfold.browse import titles

    assert titles.parse_ioreg(IOREG) == 125.0
    assert titles.parse_ioreg("nothing") is None


def test_parse_gdbus_idle():
    from keepfold.browse import titles

    assert titles.parse_gdbus_idle("(uint64 4500,)\n") == 4.5


def test_idle_seconds_mac(monkeypatch):
    from keepfold.browse import titles

    monkeypatch.setattr(titles.sys, "platform", "darwin")
    calls = []
    monkeypatch.setattr(titles, "_query", lambda args: calls.append(args) or IOREG)
    assert titles.idle_seconds() == 125.0
    assert calls == [["ioreg", "-c", "IOHIDSystem", "-d", "4"]]


def test_idle_seconds_linux_falls_back(monkeypatch):
    from keepfold.browse import titles

    monkeypatch.setattr(titles.sys, "platform", "linux")
    calls = []

    def query(args):
        calls.append(args)
        return "(uint32 30,)" if "org.freedesktop.ScreenSaver" in args else None

    monkeypatch.setattr(titles, "_query", query)
    assert titles.idle_seconds() == 30.0
    assert "org.gnome.Mutter.IdleMonitor" in calls[0]
    assert len(calls) == 2


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_idle_missing_tool(monkeypatch, platform):
    from keepfold.browse import titles

    monkeypatch.setattr(titles.sys, "platform", platform)
    monkeypatch.setattr(titles, "_query", lambda args: None)
    assert titles.idle_seconds() is None
    assert titles.idle() is False


def test_parse_pmset():
    from keepfold.browse import titles

    assert titles.parse_pmset("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1) 80%") is True
    assert titles.parse_pmset("Now drawing from 'Battery Power'\n") is False
    assert titles.parse_pmset("nothing") is None and titles.parse_pmset(None) is None


def test_parse_power_supplies():
    from keepfold.browse import titles

    f = titles.parse_power_supplies
    assert f([("Mains", "1"), ("Battery", "")]) is True
    assert f([("Mains", "0"), ("Battery", "")]) is False
    assert f([("Battery", "")]) is False
    assert f([("Mains", "0")]) is True  # no battery: a desktop
    assert f([]) is True


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_plugged_in_never_raises(monkeypatch, platform):
    from keepfold.browse import titles

    monkeypatch.setattr(titles.sys, "platform", platform)
    monkeypatch.setattr(titles, "_query", lambda args: None)  # never a real pmset
    monkeypatch.setattr(titles, "_read_supplies", lambda: [("Mains", "1")])
    assert titles.plugged_in() is (platform == "linux")
