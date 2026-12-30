"""The Ctrl+K command palette and the keys overlay: driven key by key on a `Shell` with a fake clock
(no terminal, no vault). Enter runs a command through the shell's own dispatch; the command
handlers are replaced by fakes so nothing runs."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from keepfold.tui import commands, jobs, overlays
from keepfold.tui.boot import Ctx
from keepfold.tui.canvas import Style
from keepfold.tui.state import Shell

NOW = datetime(2026, 12, 30, 9, 41).timestamp()
GOLDEN = Path(__file__).parent / "fixtures" / "tui" / "palette-120x34.txt"


@pytest.fixture
def shell() -> Shell:
    return Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False), style=Style())


def press(shell: Shell, *keys: str) -> None:
    for key in keys:
        shell.handle(key, NOW)
        shell.spawner.pump()


def type_text(shell: Shell, text: str) -> None:
    press(shell, *text)


def picture(shell: Shell, width: int = 120, height: int = 34) -> str:
    frame = shell.canvas(width, height, NOW)
    return "\n".join("".join(cell[0] for cell in row).rstrip() for row in frame.cells)


def test_ctrl_k_opens_the_palette_over_the_current_page(shell):
    shell.goto("settings", NOW)
    press(shell, "C-K")
    assert shell.overlay == overlays.PALETTE and shell.page == "settings"
    assert "Jump to a page or run a command" in picture(shell)


def test_typing_narrows_the_list_and_the_selection_follows_the_best_match(shell):
    press(shell, "C-K")
    before = len(overlays.palette_matches(""))
    type_text(shell, "bra")
    after = [item for item, _hits in overlays.palette_matches(shell.pal["q"])]
    assert len(after) < before
    assert after[0] == ("page", "Brain", "brain")
    assert "\u25b8 Brain" in picture(shell)


def test_backspace_widens_the_list_again(shell):
    press(shell, "C-K")
    type_text(shell, "brx")
    assert overlays.palette_matches("brx") == []
    press(shell, "BACKSPACE")
    assert overlays.palette_matches(shell.pal["q"])


def test_enter_on_a_page_switches_to_it_and_closes_the_palette(shell):
    press(shell, "C-K")
    type_text(shell, "brain")
    press(shell, "ENTER")
    assert shell.page == "brain" and shell.overlay is None


def test_enter_on_a_command_dispatches_it_as_typing_would(shell, monkeypatch):
    seen = []
    monkeypatch.setitem(commands.HANDLERS, "/status", lambda s, arg, now, line: seen.append(line))
    press(shell, "C-K")
    type_text(shell, "status")
    press(shell, "ENTER")
    assert seen == ["/status"]
    assert shell.overlay is None and shell.text == ""
    assert shell.history == ["/status"]


def test_enter_on_a_command_that_takes_words_puts_its_name_in_the_line(shell, monkeypatch):
    seen = []
    monkeypatch.setitem(commands.HANDLERS, "/search", lambda s, arg, now, line: seen.append(line))
    press(shell, "C-K")
    type_text(shell, "/search")  # the slash keeps the page called Search out of it
    press(shell, "ENTER")
    assert seen == [] and shell.overlay is None
    assert shell.text == "/search "


def test_the_arrows_move_the_selection_inside_the_list(shell):
    press(shell, "C-K", "DOWN", "DOWN")
    assert shell.pal["sel"] == 2
    press(shell, "UP", "UP", "UP")
    assert shell.pal["sel"] == 0


def test_escape_and_ctrl_k_close_the_palette(shell):
    press(shell, "C-K", "ESC")
    assert shell.overlay is None
    press(shell, "C-K", "C-K")
    assert shell.overlay is None


def test_a_question_mark_types_into_the_palette_not_the_keys_list(shell):
    press(shell, "C-K", "?")
    assert shell.overlay == overlays.PALETTE and shell.pal["q"] == "?"


def test_the_keys_overlay_lists_ctrl_k(shell):
    press(shell, "?")
    assert shell.overlay == overlays.KEYS
    text = picture(shell)
    assert "command palette" in text and "ctrl+k" in text
    assert "ctrl+k palette" in picture(Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False)))


def test_the_palette_picture_at_120_by_34_is_stable(shell):
    press(shell, "C-K")
    text = picture(shell) + "\n"
    if os.environ.get("KEEPFOLD_UPDATE_GOLDEN") == "1":
        GOLDEN.write_text(text, encoding="utf-8", newline="\n")
    assert text == GOLDEN.read_text(encoding="utf-8")
    assert not [ch for ch in text if ord(ch) < 32 and ch != "\n"]


@pytest.mark.parametrize(
    "line", ["/hub join --dry-run", "/hub join  --dry-run", "/hub join   -oX=1"]
)
def test_hub_join_never_hands_a_flag_to_remote_join_as_the_server(shell, line):
    type_text(shell, line)
    press(shell, "ENTER")
    assert shell.actions == [] and shell.page == "hub"


def test_hub_join_hands_the_server_over_trimmed(shell):
    type_text(shell, "/hub join  me@vps ")
    press(shell, "ENTER")
    assert [a.argv for a in shell.actions] == [["remote", "join", "me@vps"]]


def test_the_keys_overlay_never_covers_the_input_box_on_a_short_screen(shell):
    press(shell, "?")
    rows = picture(shell, 60, 20).split("\n")
    assert "ctrl+c" in "\n".join(rows) and "ctrl+k" in "\n".join(rows)
    input_top = 20 - 5
    assert rows[input_top].strip() == "\u256d" + "\u2500" * 56 + "\u256e"  # input top edge intact


def test_the_footer_keeps_quit_and_help_at_60_columns(shell):
    footer = picture(shell, 60, 20).split("\n")[-1]
    assert "ctrl+c quit" in footer and "? keys" in footer
