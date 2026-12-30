"""The shell's Settings page: what it reads, how it changes and stores each key (only in the
temp home's config), how a change reaches the next frame, and the once-a-day intro."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_tui_app import (  # noqa: F401  the fixtures and the driver of the app's own tests
    NOW,
    built,
    run_shell,
    short_boot,
    shown,
)

from keepfold import i18n, taint
from keepfold.tui import app, jobs, messages, prefs
from keepfold.tui.boot import Ctx
from keepfold.tui.canvas import Style
from keepfold.tui.state import Shell

DAY = date(2026, 12, 30)


@pytest.fixture(autouse=True)
def calm_env(monkeypatch):
    for var in ("NO_COLOR", "COLORTERM", "WT_SESSION", "TERM_PROGRAM", "KEEPFOLD_LANG"):
        monkeypatch.delenv(var, raising=False)
    yield
    messages.reset_language()  # a test that picked hi or ml must not leave it cached


def stored() -> dict:
    """The temp home's config.yaml, as the shell wrote it ({} when nothing was written)."""
    return taint.config()


def settings_shell() -> Shell:
    shell = Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False), style=Style())
    shell.goto("settings", NOW)
    shell.spawner.pump()
    return shell


def press(shell: Shell, *keys: str) -> None:
    for key in keys:
        shell.handle(key, NOW)
        shell.spawner.pump()


def select(shell: Shell, key: str) -> None:
    press(shell, *["DOWN"] * prefs.KEYS.index(key))


# ---------- reading ----------


def test_the_page_reads_every_key_with_its_default():
    shell = settings_shell()
    assert shell.prefs is not None and list(shell.prefs) == list(prefs.KEYS)
    assert shell.prefs["shell.open"] == "shell" and shell.prefs["shell.intro"] == "always"
    assert shell.prefs["shell.motion"] == "full" and shell.prefs["shell.colour"] == "auto"
    assert shell.prefs["shell.accent"] == "vermilion" and shell.prefs["edition"] == "student"
    assert shell.prefs["app.language"] == prefs.AUTO


def test_a_bad_value_in_the_config_reads_as_the_default():
    taint.write_config({"shell": {"motion": "wild", "accent": "ink"}})
    shell = settings_shell()
    assert shell.prefs["shell.motion"] == "full" and shell.prefs["shell.accent"] == "ink"


# ---------- changing ----------


def test_every_key_cycles_through_all_its_choices_and_writes_each():
    shell = settings_shell()
    for key in prefs.KEYS:
        select_row = prefs.KEYS.index(key)
        shell.pref_sel = select_row
        options = shell.pref_options[key]
        assert len(options) >= 2
        seen = [shell.prefs[key]]
        for _ in options:
            press(shell, "RIGHT")
            seen.append(shell.prefs[key])
        assert seen[-1] == seen[0] and set(seen) == set(options)
        press(shell, "ENTER", "LEFT")  # Enter goes forward, Left comes back
        assert shell.prefs[key] == seen[0]
    # nothing but the temp home was written
    assert (Path.home() / ".keepfold" / "config.yaml").is_file()


def test_a_shell_choice_lands_in_the_shell_block_and_keeps_other_keys():
    taint.write_config({"vault": "x", "shell": {"open": "help"}})
    shell = settings_shell()
    select(shell, "shell.motion")
    press(shell, "RIGHT")
    cfg = stored()
    assert cfg["shell"] == {"open": "help", "motion": "reduced"} and cfg["vault"] == "x"


def test_the_edition_goes_through_set_edition():
    shell = settings_shell()
    select(shell, "edition")
    press(shell, "RIGHT")
    assert stored()["edition"] == "personal"


def test_the_language_is_stored_as_app_language_and_auto_clears_it():
    taint.write_config({"app": {"hotkey": "x"}})
    shell = settings_shell()
    assert "en" in shell.pref_options["app.language"]
    select(shell, "app.language")
    press(shell, "RIGHT")  # auto -> the first language
    first = shell.prefs["app.language"]
    assert stored()["app"] == {"hotkey": "x", "language": first}
    assert i18n.current() == first  # the next say() reads it
    press(shell, "LEFT")
    assert stored()["app"] == {"hotkey": "x"}


def test_a_failed_write_puts_the_old_value_back_and_says_so(monkeypatch):
    shell = settings_shell()
    select(shell, "shell.accent")

    def boom(key, value):
        raise OSError("disk full")

    monkeypatch.setattr(prefs, "write", boom)
    press(shell, "RIGHT")
    assert shell.prefs["shell.accent"] == "vermilion"
    assert shell.toast and "Accent" in shell.toast[0]


def test_write_refuses_a_value_that_is_not_a_choice():
    with pytest.raises(ValueError):
        prefs.write("shell.motion", "wild")
    with pytest.raises(ValueError):
        prefs.write("shell.nothing", "x")


# ---------- live apply ----------


def test_motion_colour_and_accent_reach_the_shell_at_once():
    shell = settings_shell()
    select(shell, "shell.motion")
    press(shell, "RIGHT")
    assert shell.motion == "reduced"
    press(shell, "DOWN", "RIGHT")  # colour: auto -> 16
    assert shell.style.depth == "16"
    press(shell, "DOWN", "RIGHT")  # accent: vermilion -> ink
    assert shell.style.accent == "ink"


def test_no_color_wins_over_the_colour_setting(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    shell = settings_shell()
    select(shell, "shell.colour")
    press(shell, "RIGHT")
    assert shell.prefs["shell.colour"] == "16" and shell.style.depth == "none"
    assert prefs.style_for({"shell.colour": "auto", "shell.accent": "ink"}, {"NO_COLOR": "1"}) == (
        Style("none", "ink")
    )


def test_auto_colour_follows_the_terminal(monkeypatch):
    values = {"shell.colour": "auto", "shell.accent": "vermilion"}
    assert prefs.style_for(values, {"COLORTERM": "24bit"}).depth == "truecolor"
    assert prefs.style_for(values, {"WT_SESSION": "1"}).depth == "truecolor"
    assert prefs.style_for(values, {"TERM_PROGRAM": "WezTerm"}).depth == "truecolor"
    assert prefs.style_for(values, {}).depth == "256"


def test_the_loop_applies_a_changed_style_to_the_screen_and_stores_it(shown, built, monkeypatch):  # noqa: F811
    taint.write_config({"shell": {"intro": "never", "motion": "off"}})
    batches = [["F6"], [*["DOWN"] * 5, "RIGHT"], []]
    styles = []
    original = app.Screen.show
    monkeypatch.setattr(
        app.Screen, "show", lambda self, f: (styles.append(self.style), original(self, f))
    )
    code, _fake, driver = run_shell(shown, built, batches)
    assert code == 0 and stored()["shell"]["colour"] == "16"
    assert "Colour" in driver.frames[2] and "16" in driver.frames[2]
    assert styles[0].depth == "256" and styles[-1].depth == "16"


# ---------- the picture ----------


def _picture(width: int, height: int) -> str:
    shell = settings_shell()
    frame = shell.canvas(width, height, NOW)
    return "\n".join("".join(c[0] for c in row).rstrip() for row in frame.cells)


@pytest.mark.parametrize("size", [(150, 40), (120, 34), (80, 24)])
def test_every_key_and_its_explanation_show_at_each_size(size):
    text = _picture(*size)
    for word in ("Language", "Edition", "Start with", "Intro", "Motion", "Colour", "Accent"):
        assert word in text
    assert "Follow this computer" in text and "\x1b" not in text


def test_too_small_a_window_says_so():
    assert "Make the window" in _picture(30, 10)


def test_the_picture_at_120_by_34_is_stable(monkeypatch):
    codes = [{"code": c} for c in ("en", "hi", "ml")]  # a new language must not change the golden
    monkeypatch.setattr(i18n, "languages", lambda: codes)
    golden = Path(__file__).parent / "fixtures" / "tui" / "settings-120x34.txt"
    text = _picture(120, 34).replace("\\", "/")
    import os

    if os.environ.get("KEEPFOLD_UPDATE_GOLDEN") == "1":
        golden.write_text(text + "\n", encoding="utf-8", newline="\n")
    assert text + "\n" == golden.read_text(encoding="utf-8")


def test_the_page_before_its_read_finishes_shows_one_line():
    shell = Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False))
    shell.page = "settings"
    text = "\n".join("".join(c[0] for c in r) for r in shell.canvas(120, 34, NOW).cells)
    assert "Reading your settings" in text
    assert shell.handle("RIGHT", NOW) is None  # no read yet: the key is not the page's


# ---------- the intro, once a day ----------


def test_daily_plays_once_per_local_day(monkeypatch):
    taint.write_config({"shell": {"intro": "daily"}})
    played = []
    monkeypatch.setattr(app.intro, "play", lambda *a, **k: played.append(1) or "")
    monkeypatch.setattr(app, "_wait_for_boot", lambda *a, **k: "")
    session = SimpleNamespace(screen=None, keys=None)
    for day, expected in ((DAY, 1), (DAY, 0), (DAY + timedelta(days=1), 1), (DAY, 1)):
        settings = app.read_settings({}, no_motion=False, today=day)
        before = len(played)
        app._open(None, None, session, settings, joined=False)  # type: ignore[arg-type]
        assert len(played) - before == expected


def test_the_day_is_kept_under_the_cache_folder_not_the_vault(built):  # noqa: F811
    taint.write_config({"shell": {"intro": "daily"}})
    app.read_settings({}, no_motion=False, today=DAY)
    prefs.mark_intro_played(DAY)
    marker = Path.home() / ".keepfold" / "cache" / "shell-intro-day"
    assert marker.read_text() == DAY.isoformat()
    assert not list(built.rglob("shell-intro-day"))


def test_always_and_never_ignore_the_day():
    prefs.mark_intro_played(DAY)
    assert prefs.intro_due("always", DAY) and prefs.intro_due(None, DAY)
    assert not prefs.intro_due("never", DAY) and not prefs.intro_due("daily", DAY)
    assert prefs.intro_due("daily", DAY + timedelta(days=1))


def test_a_day_file_that_cannot_be_read_plays_the_intro(monkeypatch):
    marker = Path.home() / ".keepfold" / "cache" / "shell-intro-day"
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b"\xff\xfe")
    assert prefs.intro_due("daily", DAY)


def test_reduced_motion_still_works_with_a_daily_intro():
    taint.write_config({"shell": {"intro": "daily", "motion": "reduced"}})
    settings = app.read_settings({}, no_motion=False, today=DAY)
    assert settings.intro and settings.motion == "reduced" and settings.day == DAY
    assert (
        app.read_settings({"KEEPFOLD_NO_MOTION": "1"}, no_motion=False, today=DAY).motion == "off"
    )


def test_hindi_and_malayalam_show_as_drafts_in_the_language_options():
    from keepfold.tui.pages.settings import _option

    prefs.read()  # the page's worker: it is what finds the drafts
    assert (
        _option(prefs.LANGUAGE, "hi") == "hi (draft)"
        and _option(prefs.LANGUAGE, "ml") == "ml (draft)"
    )
    assert _option(prefs.LANGUAGE, "en") == "en" and _option("edition", "hi") == "hi"


def test_drawing_the_page_never_lists_the_language_files(monkeypatch):
    """The draw loop touches no disk: the draft marks come from the worker's read."""
    shell = settings_shell()
    shell.pref_sel = prefs.KEYS.index(prefs.LANGUAGE)

    def boom():
        raise AssertionError("the draw loop listed the language files")

    monkeypatch.setattr(i18n, "languages", boom)
    assert "hi (draft)" in "\n".join(
        "".join(cell[0] for cell in row) for row in shell.canvas(120, 34, NOW).cells
    )


# ---------- rapid changes ----------


def test_the_last_of_two_rapid_changes_is_the_one_on_disk_whatever_order_the_writes_run_in():
    queued = []
    shell = settings_shell()
    select(shell, "shell.intro")  # always
    shell.spawner = SimpleNamespace(
        spawn=lambda work, done, keep=False: queued.append((work, done))
    )
    shell.handle("RIGHT", NOW)  # daily
    shell.handle("RIGHT", NOW)  # never
    assert shell.prefs["shell.intro"] == "never" and len(queued) == 2
    for work, _ in reversed(queued):  # two threads: the older one happens to run last
        work()
    assert stored()["shell"]["intro"] == "never"


def test_a_failed_older_write_does_not_undo_a_newer_choice_that_was_stored(monkeypatch):
    queued = []
    shell = settings_shell()
    select(shell, "shell.intro")  # always
    shell.spawner = SimpleNamespace(
        spawn=lambda work, done, keep=False: queued.append((work, done))
    )
    shell.handle("RIGHT", NOW)  # daily
    shell.handle("RIGHT", NOW)  # never
    real, calls = prefs.write, []

    def flaky(key, value):
        calls.append(value)
        if len(calls) == 1:
            raise OSError("config locked")
        real(key, value)

    monkeypatch.setattr(prefs, "write", flaky)
    for work, done in queued:
        try:
            result = work()
        except OSError as e:
            result = e
        done(result)
    assert stored()["shell"]["intro"] == "never"
    assert shell.prefs["shell.intro"] == "never"  # what the page shows is what is stored


def test_settings_values_and_language_names_follow_the_ui_language(monkeypatch):
    from keepfold.tui import messages
    from keepfold.tui.pages.settings import _option

    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    messages.reset_language()
    try:
        assert _option("shell.intro", "never") == "कभी नहीं"
        assert _option(prefs.LANGUAGE, "hi").startswith("हिन्दी")  # maybe "(draft)" after
        assert _option("shell.colour", "16") == "16"
    finally:
        monkeypatch.delenv("KEEPFOLD_LANG")
        messages.reset_language()
