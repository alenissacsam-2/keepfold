"""The shell's app (keepfold.tui.app and its pages): driven with a fake terminal, scripted keys and
a fake clock, on a fixture vault. No real terminal, no network, the temp home of the tests.

`Driver` plays the part of the keyboard: it types nothing until the first shell frame is drawn,
then hands out one scripted batch per loop pass and records the screen the previous batch left.
"""

from __future__ import annotations

import os
import time
import types
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from conftest import note

from keepfold import crashlog, index_store, taint
from keepfold.capture import CAPTURE_MAX
from keepfold.catalog import Catalog
from keepfold.events import local_day
from keepfold.index import Index
from keepfold.tui import app, boot, canvas, data, fold, intro, jobs, term
from keepfold.tui import state as state_mod
from keepfold.tui.boot import Ctx, Outcome
from keepfold.tui.state import Shell
from keepfold.vault import Vault

NOW = datetime(2026, 12, 30, 9, 41).timestamp()  # local time: the greeting follows the hour
ESC_SEQ = "\x1b"
GOLDEN = Path(__file__).parent / "fixtures" / "tui" / "home-120x34.txt"


def screen_text(frame: canvas.Canvas) -> str:
    """A canvas as plain text, one line per row, trailing space removed."""
    return "\n".join("".join(cell[0] for cell in row).rstrip() for row in frame.cells)


class Driver:
    """A key source: `pre` is typed at once (the intro-time typing), then nothing until a shell
    frame is on screen, then one batch per read. A batch item that is callable is run, not typed.
    `frames` holds the screen as each batch found it, `frames[0]` being the one before any key."""

    def __init__(self, batches, pre=(), arm="Settings"):
        self.pre, self.batches, self.arm = list(pre), [list(b) for b in batches], arm
        self.frames: list[str] = []
        self.last: canvas.Canvas | None = None
        self.closed = False

    def read(self) -> list[str]:
        if self.pre:
            keys, self.pre = self.pre, []
            return keys
        if self.last is None:
            return []  # nothing drawn yet
        text = screen_text(self.last)
        if self.arm not in text:
            return []  # the shell has not drawn yet: the wait line, or the intro
        self.frames.append(text)
        batch = self.batches.pop(0) if self.batches else ["C-C"]
        for item in batch:
            if callable(item):
                item()
        return [item for item in batch if not callable(item)]

    def close(self) -> None:
        self.closed = True


def idle(seconds: float) -> None:
    """The pause between frames: a real millisecond, so the boot thread gets the interpreter."""
    time.sleep(0.001)


class Tick:
    """A clock that moves a sixtieth of a second per look."""

    def __init__(self):
        self.t = NOW

    def __call__(self) -> float:
        self.t += 1 / 60
        return self.t


@pytest.fixture(autouse=True)
def quiet_config(monkeypatch):
    """No intro and no motion: the opening is a plain wait, so a test is quick and exact."""
    cfg = {"shell": {"intro": "never", "motion": "off"}}
    monkeypatch.setattr(taint, "config", lambda: cfg)


@pytest.fixture(autouse=True)
def short_boot(monkeypatch):
    """Boot config, vault and home only: no search index, brain probe or model warm-up."""
    steps = [
        boot.Planned("config", boot.step_config),
        boot.Planned("vault", boot.step_vault, hold=True),
        boot.Planned("home", boot.step_home),
    ]
    monkeypatch.setattr(boot, "plan", lambda joined: steps)
    monkeypatch.setattr(boot, "step_model", lambda ctx: Outcome(boot.SKIPPED, "test"))


@pytest.fixture
def built(root_committed):
    """The fixture vault plus one page with a hostile title, its store built and then forgotten
    as by a process that never opened it (what `keepfold` finds on a cold start)."""
    note(
        root_committed,
        "projects/hostile.md",
        'id: hostile\ntitle: "Roadmap \\e[31mred \\u202eevil"\nkind: project\n',
        "# H\n\nbody",
    )
    v = Vault(root_committed)
    Index(v, Catalog.load(v))
    index_store.release_root(root_committed)
    return root_committed


@pytest.fixture
def shown(monkeypatch):
    """Every canvas the screen is asked to show, by the driver that is reading them."""
    box: dict = {"driver": None}
    original = canvas.Screen.show

    def show(self, frame):
        if box["driver"] is not None:
            box["driver"].last = frame
        original(self, frame)

    monkeypatch.setattr(canvas.Screen, "show", show)
    return box


def run_shell(
    shown, root, batches, *, pre=(), arm="Settings", cols=120, rows=34, fake=None, **seam_args
):
    """Run `app.main` to its end; returns (exit code, the fake terminal, the driver)."""
    fake = fake or term.FakeTerm(cols, rows)
    driver = Driver(batches, pre, arm)
    shown["driver"] = driver
    seams = app.Seams(
        term=fake,
        keys=driver,
        clock=Tick(),
        sleep=idle,
        threaded=False,
        ctx=Ctx(vault_arg=root),
        **seam_args,
    )
    return app.main(seams=seams), fake, driver


def typed(line: str) -> list[str]:
    return [*line, "ENTER"]


# ---------- the home page ----------


def test_the_home_frame_shows_the_real_fixture_counts(shown, built):
    facts = data.home(built, datetime.now(UTC))
    code, _fake, driver = run_shell(shown, built, [[]])
    assert code == 0 and driver.closed
    first = driver.frames[0]
    assert f"{facts['pages']:,} pages" in first
    assert f"{facts['due']:,} due today" in first
    assert "Recent" in first and "brain off" in first


def test_a_hostile_page_title_cannot_put_a_control_character_on_screen(shown, built):
    _code, fake, driver = run_shell(shown, built, [[]])
    assert "Roadmap" in driver.frames[0]
    assert "evil" in driver.frames[0] and "\u202e" not in driver.frames[0]
    body = fake.output.replace("\x1b[", "").replace("\x1b", "")  # the renderer's own sequences
    assert "\u202e" not in body and "\x9b" not in body
    assert "\x1b[31mred" not in fake.output


def test_letters_typed_before_the_shell_opened_are_in_the_input(shown, built):
    _code, _fake, driver = run_shell(shown, built, [[]], pre="hello")
    assert "\u203a hello" in driver.frames[0]
    assert "Ask your memory" not in driver.frames[0]


def test_the_header_names_the_vault_and_the_tabs_show_the_due_count(shown, built):
    facts = data.home(built, datetime.now(UTC))
    _code, _fake, driver = run_shell(shown, built, [[]])
    header, tabs = driver.frames[0].split("\n")[:2]
    assert "KEEPFOLD" in header and "brain off" in header
    assert all(label in tabs for label in ("Home", "Today", "Search", "Brain", "Hub", "Settings"))
    assert (f"Today {facts['due']}" in tabs) == bool(facts["due"])


# ---------- keys, popup, overlays ----------


def test_the_slash_popup_lists_the_fuzzy_matches(shown, built):
    _code, _fake, driver = run_shell(shown, built, [["/", "h"], ["ESC"], []])
    popup = driver.frames[1]
    assert "\u203a /h" in popup and "\u25b8 /home" in popup and "the welcome page" in popup
    assert "/quit" not in popup  # no `h` in it: not a match
    assert "the welcome page" not in driver.frames[2] and "Ask your memory" in driver.frames[2]


def test_help_opens_the_keys_overlay_and_escape_closes_it(shown, built):
    _code, _fake, driver = run_shell(shown, built, [typed("/help"), ["ESC"], []])
    assert "Keys" in driver.frames[1] and "esc to close" in driver.frames[1]
    assert "F1 - F6" in driver.frames[1]
    assert "command palette" in driver.frames[1]  # the keys list names Ctrl+K
    assert "esc to close" not in driver.frames[2]


def test_a_question_mark_on_an_empty_line_opens_the_keys(shown, built):
    _code, _fake, driver = run_shell(shown, built, [["?"], ["?"], []])
    assert "esc to close" in driver.frames[1]
    assert "esc to close" not in driver.frames[2]


def test_function_keys_move_between_the_pages(shown, built):
    _code, _fake, driver = run_shell(shown, built, [["F2"], ["F5"], ["F1"], []])
    assert any(
        s in driver.frames[1]
        for s in ("Reading your plan", "Next 7 days", "Could not read your plan")
    )  # F2 = Today
    assert "No hub joined" in driver.frames[2]  # F5 is the Hub page (no hub in the fixture)
    assert "No hub joined" not in driver.frames[3]  # F1 is Home again


def test_quit_leaves_with_the_closing_line(shown, built, capsys):
    code, _fake, _driver = run_shell(shown, built, [typed("/quit")])
    assert code == 0
    assert "Keepfold closed" in capsys.readouterr().out


# ---------- commands ----------


def test_a_child_command_shows_its_output_in_the_transcript(shown, built, monkeypatch):
    seen = []

    def run_child(argv, columns):
        seen.append((argv, columns))
        return jobs.Result(0, ["vault   ok", "search  fresh"])

    monkeypatch.setattr(jobs, "run_child", run_child)
    _code, _fake, driver = run_shell(shown, built, [typed("/status"), []])
    assert seen == [(["status"], 112)]
    assert "\u203a /status" in driver.frames[1]
    assert "vault   ok" in driver.frames[1] and "search  fresh" in driver.frames[1]


def test_plain_words_are_a_recall_and_reach_the_child_as_one_argument(shown, built, monkeypatch):
    seen = []
    monkeypatch.setattr(
        jobs, "run_child", lambda argv, columns: seen.append(argv) or jobs.Result(1, ["boom"])
    )
    _code, _fake, driver = run_shell(shown, built, [typed("--vault x lifetimes"), []])
    assert seen == [["recall", "--", "--vault x lifetimes"]]  # a flag-looking word stays text
    assert "boom" in driver.frames[1] and "exited with code 1" in driver.frames[1]


def test_a_command_without_the_words_it_needs_asks_for_them(shown, built, monkeypatch):
    monkeypatch.setattr(jobs, "run_child", lambda *a: pytest.fail("nothing to run"))
    _code, _fake, driver = run_shell(shown, built, [typed("/recall"), []])
    assert "What should I look for?" in driver.frames[1]


def test_an_unknown_command_says_so(shown, built):
    _code, _fake, driver = run_shell(shown, built, [typed("/nope"), []])
    assert "Unknown command /nope" in driver.frames[1]


def test_child_output_has_its_escape_sequences_removed():
    text = "\x1b[31mred\x1b[0m line\n\x1b]0;title\x07next\x1b[2J\n\n"
    assert jobs.clean_output(text, 40) == ["red line", "next"]
    assert jobs.clean_output("x" * 50, 10) == ["x" * 9 + "\u2026"]


def test_a_child_that_cannot_start_or_times_out_is_a_line_not_a_crash(shown, built, monkeypatch):
    results = iter([jobs.Result(-1, [], "timeout"), jobs.Result(-1, [], "start: OSError")])
    monkeypatch.setattr(jobs, "run_child", lambda *a: next(results))
    _code, _fake, driver = run_shell(shown, built, [typed("/status"), typed("/status"), []])
    assert "stopped after 120 s" in driver.frames[2]
    assert "could not start: OSError" in driver.frames[2]


def test_the_child_runs_keepfold_with_no_stdin_and_no_colour(monkeypatch):
    seen = {}

    class FakeChild:
        returncode = 0

        def __init__(self, argv, **kwargs):
            seen.update(argv=argv, **kwargs)

        def communicate(self, timeout=None):
            return b"ok\n", b"warn\n"

        def poll(self):
            return 0

    monkeypatch.setattr(jobs.subprocess, "Popen", FakeChild)
    result = jobs.run_child(["status"], 90)
    assert result == jobs.Result(0, ["ok", "warn"])
    assert seen["argv"][1:] == ["-m", "keepfold", "status"]
    assert seen["stdin"] is jobs.subprocess.DEVNULL and "shell" not in seen
    assert seen["env"]["NO_COLOR"] == "1" and seen["env"]["COLUMNS"] == "90"


def test_doctor_fix_and_setup_give_the_terminal_back(shown, built):
    calls = []
    prompts = []
    _code, fake, driver = run_shell(
        shown,
        built,
        [
            typed("/setup"),
            [],
            typed("/doctor --fix"),
            [],
        ],  # a suspend reads and drops the keys typed meanwhile
        attached=lambda argv: calls.append(argv) or 0,
        wait_enter=prompts.append,
    )
    assert calls == [["setup"], ["doctor", "--fix"]]
    assert prompts == ["Press Enter to return to Keepfold"] * 2
    assert "/doctor --fix finished" in driver.frames[-1] and "/setup finished" in driver.frames[-1]
    assert fake.output.count("\x1b[?1049h") == 3 and fake.output.count("\x1b[?1049l") == 3
    assert fake.output.count("\x1b[2J") >= 3  # each return repaints the whole screen


def test_a_doctor_flag_that_is_not_fix_is_refused(shown, built):
    _code, _fake, driver = run_shell(
        shown,
        built,
        [typed("/doctor --vault /private"), []],
        attached=lambda argv: pytest.fail(argv),
    )
    assert "only --fix goes after /doctor" in driver.frames[1]


# ---------- /add ----------


def _journal_text(root: Path) -> str:
    day = date.fromisoformat(local_day(datetime.now(UTC)))
    path = Vault(root).path_for("journal", day.isoformat())
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def test_add_saves_through_capture_on_the_vault(shown, built):
    _code, _fake, driver = run_shell(shown, built, [typed("/add call mom about the form"), []])
    frame = driver.frames[1]
    assert "Saved: Added to today's journal" in frame
    assert "call mom about the form" in _journal_text(built)


def test_add_shows_the_cores_refusal_and_writes_nothing(shown, built):
    before = _journal_text(built)
    long_line = "x" * (CAPTURE_MAX + 1)
    _code, _fake, driver = run_shell(shown, built, [typed("/add " + long_line), typed("/add"), []])
    assert "Keep it to 1,000 characters" in driver.frames[1]
    assert "Add what?" in driver.frames[2]
    assert _journal_text(built) == before


def test_a_saved_thought_reads_the_home_facts_again(shown, built, monkeypatch):
    reads = []
    original = data.home
    monkeypatch.setattr(data, "home", lambda root, now: reads.append(1) or original(root, now))
    run_shell(shown, built, [typed("/add a thought"), []])
    assert len(reads) == 2  # the boot's read, then the one after the save
    reads.clear()
    run_shell(shown, built, [typed("/add"), []])
    assert len(reads) == 1  # nothing saved: no second read


# ---------- the terminal ----------


def test_ctrl_c_puts_the_terminal_back(shown, built):
    code, fake, driver = run_shell(shown, built, [["C-C"]])
    assert code == 0 and driver.closed
    last = fake.writes[-1]
    assert "\x1b[0m" in last and "\x1b[?25h" in last and last.endswith("\x1b[?1049l")
    assert fake.output.index("\x1b[?1049h") < fake.output.index("\x1b[?1049l")


def test_a_crash_is_one_stderr_line_and_the_terminal_is_still_put_back(
    shown, built, monkeypatch, capsys
):
    logged = []
    monkeypatch.setattr(crashlog, "record", lambda where, error: logged.append((where, error)))

    def boom(self, width, height, now):
        raise RuntimeError("note text must not leak")

    monkeypatch.setattr(Shell, "canvas", boom)
    code, fake, _driver = run_shell(shown, built, [[]])
    assert code == 1
    err = capsys.readouterr().err
    assert "keepfold shell stopped: RuntimeError" in err and "note text" not in err
    assert logged and logged[0][0] == "tui"
    assert fake.writes[-1].endswith("\x1b[?1049l")


def test_a_console_that_cannot_draw_gets_the_help(monkeypatch):
    class NoVt(term.FakeTerm):
        def __enter__(self):
            raise term.TermError("no escape sequences")

    helped = []
    monkeypatch.setattr(app, "_print_help", lambda: helped.append(1) or 0)
    seams = app.Seams(term=NoVt(), keys=Driver([]), ctx=Ctx())
    assert app.main(seams=seams) == 0 and helped == [1]


def test_resize_redraws_at_the_new_size(shown, built):
    fake = term.FakeTerm(120, 34)

    def shrink():
        fake.cols, fake.rows = 90, 30

    _code, _fake, driver = run_shell(shown, built, [[shrink], [], []], fake=fake)
    wide, narrow = driver.frames[0].split("\n"), driver.frames[1].split("\n")
    assert len(wide) == 34 and len(narrow) == 30
    assert max(map(len, narrow)) <= 90 and "KEEPFOLD" in narrow[0]
    assert fake.output.count("\x1b[2J") >= 2  # the first paint and the one after the resize


def test_a_window_that_is_too_small_says_so(shown, built):
    _code, _fake, driver = run_shell(shown, built, [[]], cols=50, rows=12, arm="Make the window")
    assert "Make the window a little bigger (60 x 20)" in driver.frames[0]
    assert "KEEPFOLD" not in driver.frames[0]


def test_the_shell_reads_the_motion_and_colour_settings(monkeypatch):
    cfg = {"shell": {"motion": "reduced", "colour": "16", "accent": "ink", "intro": "never"}}
    monkeypatch.setattr(taint, "config", lambda: cfg)
    settings = app.read_settings({"KEEPFOLD_NO_MOTION": "0"}, no_motion=False)
    assert (settings.motion, settings.style.depth, settings.style.accent) == (
        "reduced",
        "16",
        "ink",
    )
    assert settings.intro is False
    assert app.read_settings({"KEEPFOLD_NO_MOTION": "1"}, no_motion=False).motion == "off"
    assert app.read_settings({}, no_motion=True).motion == "off"
    monkeypatch.setattr(taint, "config", lambda: {"shell": {"motion": "wild", "colour": 3}})
    assert app.read_settings({}, no_motion=False).motion == "full"


# ---------- the picture ----------


def _golden_shell() -> Shell:
    mtime = int(datetime(2026, 12, 30, 7, 41).timestamp() * 1e9)
    recent = [
        {"id": "a", "kind": "note", "title": "Rust lifetimes: notes", "mtime_ns": mtime},
        {
            "id": "b",
            "kind": "note",
            "title": "Bayes, worked examples",
            "mtime_ns": mtime - 5 * 3600 * 10**9,
        },
        {
            "id": "c",
            "kind": "journal",
            "title": "Journal, 29 Dec",
            "mtime_ns": mtime - 26 * 3600 * 10**9,
        },
    ]
    facts = {
        "counts": {"note": 800, "journal": 484},
        "pages": 1284,
        "changed_since_yesterday": 3,
        "recent": recent,
        "due": 12,
        "due_titles": ["Rust lifetimes", "Bayes' theorem", "Krebs cycle"],
        "status": {
            "brain": {"running": True, "pid": 1},
            "index": {"state": "ready", "pages": 1284},
            "ai_apps": True,
        },
    }
    ctx = Ctx(root=Path.home() / "LearnerVault", home=facts)
    return Shell(ctx, version="0.22.0")


def _stable(monkeypatch) -> None:
    """The vault name uses this OS's path separator."""
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "~/LearnerVault"))


def test_the_home_picture_at_120_by_34_is_stable(monkeypatch):
    _stable(monkeypatch)
    text = screen_text(_golden_shell().canvas(120, 34, NOW))
    if os.environ.get("KEEPFOLD_UPDATE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(text + "\n", encoding="utf-8", newline="\n")
    assert text + "\n" == GOLDEN.read_text(encoding="utf-8")
    assert not [ch for ch in text if ord(ch) < 32 and ch != "\n"]


def test_the_slash_popup_picture_at_80_by_24(monkeypatch):
    _stable(monkeypatch)
    shell = _golden_shell()
    shell.set_text("/s", NOW)
    lines = screen_text(shell.canvas(80, 24, NOW)).split("\n")
    rows = [line.strip("\u2502 ") for line in lines if line.strip().startswith("\u2502")]
    assert any(row.startswith("\u25b8 /study") for row in rows)
    assert any(row.startswith("/search") for row in rows) and "\u203a /s" in "\n".join(lines)


# ---------- the real intro and fold ----------


def test_the_real_intro_and_fold_open_onto_home_and_typing_ahead_is_kept(shown, built, monkeypatch):
    monkeypatch.setattr(taint, "config", lambda: {"shell": {"motion": "reduced"}})
    _code, fake, driver = run_shell(shown, built, [[]] * 400, pre="ab")  # the unfold reads some
    assert "\u203a ab" in driver.frames[-1] and "KEEPFOLD" in driver.frames[-1]
    assert fake.output.count("\x1b[?1049h") == 1 and fake.writes[-1].endswith("\x1b[?1049l")
    assert "\u2501" * 120 in fake.output  # the eye-white crease of the fold between intro and Home


def test_the_intro_is_not_played_when_the_config_says_never(shown, built, monkeypatch):
    monkeypatch.setattr(intro, "play", lambda *a, **k: pytest.fail("the intro must not play"))
    monkeypatch.setattr(fold, "unfold", lambda *a, **k: pytest.fail("nothing to unfold"))
    _code, _fake, driver = run_shell(shown, built, [[]])
    assert "KEEPFOLD" in driver.frames[0]


def test_the_intro_gets_the_boot_and_the_warm_up(shown, built, monkeypatch):
    seen = {}

    def play(screen, keys, start, *, joined, mode, warm=None, sleep=None):
        seen.update(joined=joined, mode=mode, first=start.plan[0].label, warm=warm)
        return ""

    monkeypatch.setattr(taint, "config", dict)
    monkeypatch.setattr(app.intro, "play", play)
    run_shell(shown, built, [[]])
    assert (seen["joined"], seen["mode"], seen["first"]) == (False, "full", "config")
    assert seen["warm"].plan[0].label == "model"


def test_quitting_during_an_upgrade_still_waits_when_the_terminal_is_gone():
    """The "finishing" line cannot be drawn on a closed terminal; the upgrade is still joined."""
    joined = []

    class Upgrading:
        def must_finish(self):
            return True

        def join(self):
            joined.append(True)

    class Gone:
        def show(self, _canvas):
            raise BrokenPipeError("terminal went away")

    term = types.SimpleNamespace(size=lambda: (80, 24))
    session = app.Session(term, Gone(), None, app.Seams())  # ty: ignore[invalid-argument-type]
    app._finish_boot(Upgrading(), session)  # ty: ignore[invalid-argument-type]
    assert joined == [True]


def test_the_crash_line_is_dropped_quietly_when_stderr_is_gone(monkeypatch):
    class Gone:
        def write(self, _text):
            raise BrokenPipeError("terminal went away")

    monkeypatch.setattr(app.sys, "stderr", Gone())
    app._report_crash(RuntimeError("x"))  # the crash log still gets it; nothing raises here


def test_finish_waits_for_a_kept_write_but_not_for_other_work():
    import threading

    gate, wrote = threading.Event(), []
    spawner = jobs.Spawner()
    spawner.spawn(lambda: wrote.append(gate.wait(5)), lambda _r: None, keep=True)
    spawner.spawn(lambda: gate.wait(5), lambda _r: None)  # a read: never waited for
    threading.Timer(0.2, gate.set).start()
    spawner.finish(5)
    assert wrote == [True]


def test_finish_gives_up_after_its_timeout():
    import threading

    stuck = threading.Event()
    spawner = jobs.Spawner()
    spawner.spawn(lambda: stuck.wait(5), lambda _r: None, keep=True)
    started = time.monotonic()
    spawner.finish(0.1)
    assert time.monotonic() - started < 2
    stuck.set()


def test_leaving_the_shell_waits_for_the_writes(shown, built, monkeypatch):
    waited = []
    monkeypatch.setattr(jobs.Spawner, "finish", lambda self, timeout: waited.append(timeout))
    code, _fake, _driver = run_shell(shown, built, [[]])
    assert code == 0 and waited == [app.WRITE_WAIT_S]


# ---------- paste ----------


def test_a_multi_line_paste_fills_one_input_line_and_runs_nothing(monkeypatch):
    from test_tui_keys import win_read

    ran = []
    monkeypatch.setattr(jobs, "run_child", lambda *a, **k: ran.append(a))
    shell = Shell(Ctx(root=None), version="x")
    shell.handle("x", NOW)
    for key in win_read(*"/status\r/doctor\r\nwhy is it slow?\r"):  # a Windows paste: bare \r
        assert shell.handle(key, NOW) is None
    assert shell.text == "x/status /doctor why is it slow?" and shell.cur == len(shell.text)
    assert not shell.log and not shell.spawner.running and not ran


def test_a_paste_goes_in_at_the_cursor_and_stops_at_the_input_limit():
    shell = Shell(Ctx(root=None), version="x")
    for key in "ab":
        shell.handle(key, NOW)
    shell.handle("LEFT", NOW)
    shell.handle("PASTE:XY", NOW)
    assert shell.text == "aXYb" and shell.cur == 3
    shell.handle("PASTE:" + "z" * 5000, NOW)
    assert len(shell.text) == state_mod.INPUT_LIMIT


def test_a_paste_is_not_typed_into_an_open_overlay():
    shell = Shell(Ctx(root=None), version="x")
    shell.handle("C-K", NOW)
    before = dict(shell.pal)
    shell.handle("PASTE:/quit", NOW)
    assert shell.overlay and shell.pal == before and shell.text == ""


def test_typed_keys_and_ctrl_c_still_work_around_a_paste():
    shell = Shell(Ctx(root=None), version="x")
    for key in ["a", "PASTE:b c", "d"]:
        shell.handle(key, NOW)
    assert shell.text == "ab cd"
    assert shell.handle("C-C", NOW) == "quit"


def test_the_keys_overlay_leaves_the_tab_row_and_the_input_box_whole_at_80_by_24(shown, built):
    _code, _fake, driver = run_shell(shown, built, [["?"], []], cols=80, rows=24)
    lines = driver.frames[1].split("\n")
    assert "esc to close" in driver.frames[1]
    assert "Home" in lines[1] and "Settings" in lines[1]  # the tab row is not drawn over
    assert lines[19].startswith(" \u256d\u2500") and lines[19].count("\u256d") == 1  # input top


def test_a_page_summary_too_long_for_the_row_ends_in_an_ellipsis():
    from keepfold.tui import chrome

    c = canvas.Canvas(40, 6)
    chrome.page_head(
        c,
        chrome.Grid(2, 36, 4, 5),
        "Settings",
        "7 settings \u00b7 saved in ~/.keepfold/config.yaml",
        [],
    )
    row = screen_text(c).split("\n")[4]
    assert row.endswith("\u2026") and len(row) <= 38
