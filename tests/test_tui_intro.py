"""The intro, the fold and the mascot (tui/intro.py, fold.py, mascot.py), with no terminal:
frames are canvases, time is a number, the show runs on a fake clock and a recording screen."""

import os
import re
import statistics
import time
from pathlib import Path

import pytest

from keepfold.tui import boot as boot_mod
from keepfold.tui import fold, intro, intro_text, mascot
from keepfold.tui.boot import FAIL, OK, PENDING, RUNNING, SKIPPED, WARN, Boot, Planned, Step
from keepfold.tui.canvas import BLANK, CREASE, EYE, Canvas, Screen
from keepfold.tui.intro import Row
from keepfold.tui.term import FakeTerm

GOLDEN = Path(__file__).parent / "fixtures" / "tui"
LOCAL = ["config", "vault", "home", "index", "model", "brain"]
DETAIL = {
    "config": "en",
    "vault": "current",
    "home": "1284",
    "index": "ready",
    "model": "bge-small",
}


@pytest.fixture(autouse=True)
def _fixed_version(monkeypatch):
    monkeypatch.setattr(intro, "_version", lambda: "9.9.9")


def text_of(c: Canvas) -> str:
    return "\n".join("".join(cell[0] for cell in row).rstrip() for row in c.cells)


def rows_at(t: float, labels=LOCAL, speed=0.35) -> list[Row]:
    """Steps that each take `speed` seconds, one after the other from t=0.3."""
    out, clock = [], 0.3
    for label in labels:
        if t < clock:
            out.append(Row(label))
        elif t < clock + speed:
            out.append(Row(label, RUNNING, "", clock))
        else:
            out.append(Row(label, OK, DETAIL.get(label, "running"), clock, round(speed * 1000)))
        clock += speed
    return out


def frame(w=120, h=34, t=1.2, rows=None, bar=0.3, **kw) -> Canvas:
    kw.setdefault("mode", "full")
    kw.setdefault("joined", False)
    return intro.frame(w, h, t, rows if rows is not None else rows_at(t), bar, **kw)


# ---------- frames ----------


@pytest.mark.parametrize("t", [0.05, 0.2, 0.6, 1.2, 2.9])
def test_frame_text_snapshots(t):
    got = text_of(frame(t=t)) + "\n"
    path = GOLDEN / f"intro-120x34-{t}.txt"
    if os.environ.get("KEEPFOLD_UPDATE_GOLDEN"):
        path.write_bytes(got.encode("utf-8"))
    assert got == path.read_text(encoding="utf-8")


def test_a_frame_is_a_function_of_its_inputs():
    a, b = frame(t=0.9), frame(t=0.9)
    assert a.cells == b.cells
    assert frame(t=0.9).cells != frame(t=1.4).cells


def test_the_show_clock_can_run_ahead_of_the_wall_clock_after_a_skip():
    skipped = frame(t=0.2, tv=2.0, rows=rows_at(0.2))
    assert "KEEPFOLD" not in text_of(skipped)  # block letters, not the word
    assert text_of(skipped).count("\u2588") > 150  # the name is whole
    assert text_of(frame(t=0.2, rows=rows_at(0.2))).count("\u2588") < 40


SPACES = [(x, r) for r in range(6) for x in range(intro.WM_W) if intro.WORDMARK[r][x] == " "]
SHAPES = set(intro.SHAPES_INK + intro.SHAPES_SHADOW)


def test_decode_never_scrambles_a_space_cell():
    lay = intro.layout(120, 34, 6)
    for i in range(220):
        tv = i * 0.01
        c = Canvas(120, 34)
        intro.draw_wordmark(c, lay, tv, tv, "full")
        for x, r in SPACES:
            assert c.cells[lay.wy + r][lay.wx + x] is BLANK, (tv, x, r)
        whole = frame(t=tv)
        for x, r in SPACES:
            assert whole.cells[lay.wy + r][lay.wx + x][0] not in SHAPES, (tv, x, r)


def test_ink_cells_scramble_in_their_own_shape_then_settle():
    lay = intro.layout(120, 34, 6)
    block = next((x, r) for x, r in intro.INK if intro.WORDMARK[r][x] == "\u2588")
    line = next((x, r) for x, r in intro.INK if intro.WORDMARK[r][x] != "\u2588")
    for (x, r), shapes in ((block, intro.SHAPES_INK), (line, intro.SHAPES_SHADOW)):
        tv = intro.WORD_T[r][x] + 0.05
        c = Canvas(120, 34)
        intro.draw_wordmark(c, lay, tv, tv, "full")
        assert c.cells[lay.wy + r][lay.wx + x][0] in shapes
        c = Canvas(120, 34)
        intro.draw_wordmark(c, lay, tv + 0.5, tv + 0.5, "full")
        assert c.cells[lay.wy + r][lay.wx + x][0] == intro.WORDMARK[r][x]


def rows_in(states: list[str], labels=LOCAL) -> list[Row]:
    return [
        Row(lab, st, "ok" if st == OK else "", 0.5, 100)
        for lab, st in zip(labels, states, strict=True)
    ]


@pytest.mark.parametrize("labels", [LOCAL, ["config", "hub"]])
def test_boot_rows_are_reserved_for_every_step(labels):
    n = len(labels)
    states = [
        [PENDING] * n,
        [RUNNING] + [PENDING] * (n - 1),
        [OK] * (n - 1) + [RUNNING],
        [OK] * n,
        [WARN, FAIL] + [SKIPPED] * (n - 2),
    ]
    seen = set()
    for st in states:
        c = frame(t=3.0, rows=rows_in(st, labels), bar=0.5)
        lay = intro.layout(120, 34, n)
        lines = text_of(c).split("\n")
        for i, lab in enumerate(labels):  # each step has its own line from the first frame
            assert intro_text.label(lab) in lines[lay.log_y + i]
        seen.add(next(i for i, ln in enumerate(lines) if "%" in ln))
    assert seen == {lay.prog_y}  # the bar never moves
    assert lay.prog_y == lay.log_y + n + 1  # one blank row under the log


def test_the_boot_log_shows_the_real_details_and_the_hub_goes_live():
    rows = [
        Row("config", OK, "en", 0.3, 60),
        Row("hub", RUNNING, "", 1.0),
        Row("vault", WARN, "vault_busy", 0.5, 20),
    ]
    text = text_of(frame(t=3.5, rows=rows, joined=True))
    assert "config.yaml" in text and "connecting \u00b7 2.5 s" in text
    assert "vault busy, retrying" in text
    assert "connecting" not in text_of(frame(t=3.5, rows=rows, joined=False))


def test_progress_counts_the_steps_the_intro_waits_for():
    rows = [Row("a", OK), Row("b", RUNNING), Row("c", PENDING, critical=False)]
    assert intro.progress(rows) == 0.5
    assert intro.progress([Row("a", OK, critical=False), Row("b", RUNNING, critical=False)]) == 0.5
    assert intro.progress([]) == 1.0
    assert intro.progress([Row("a", SKIPPED), Row("b", FAIL)]) == 1.0


def test_the_bar_never_moves_backwards_and_reaches_its_target():
    bar, seen = 0.0, []
    targets = [0.0, 0.2, 0.2, 0.5, 0.5, 0.5, 1.0] + [1.0] * 60
    for i, target in enumerate(targets):
        bar = intro.eased_bar(bar, target, 1 / 60 if i % 3 else 0.0)
        seen.append(bar)
    assert seen == sorted(seen) and seen[-1] == 1.0
    assert intro.eased_bar(0.7, 0.3, 0.5) == 0.7  # a lower target never pulls it back


def test_mode_off_is_the_finished_logo_and_boot_log_with_no_fragments(monkeypatch):
    def boom(*a):
        raise AssertionError("fragments drawn")

    monkeypatch.setattr(intro, "draw_fragments", boom)
    monkeypatch.setattr(intro, "draw_memory", boom)
    monkeypatch.setattr(intro, "draw_orbit", boom)
    first = text_of(frame(t=0.0, mode="off", rows=rows_at(0.0)))
    assert first == text_of(frame(t=0.0, mode="off", rows=rows_at(0.0)))
    assert first.count("\u2588") > 150 and "your local second brain" in first
    assert "config" in first and "\u203a" not in first.split("config")[0]
    running = text_of(frame(t=0.4, mode="off", rows=rows_at(0.4)))
    assert "\u203a" in running  # no spinner: a still marker
    assert (
        frame(t=0.0, mode="off", rows=rows_at(0.0)).cells
        == frame(t=0.0, mode="off", rows=rows_at(0.0)).cells
    )


def test_reduced_draws_no_fragment_flight_but_does_show_the_logo(monkeypatch):
    monkeypatch.setattr(intro, "draw_fragments", lambda *a: pytest.fail("fragments"))
    assert text_of(frame(t=2.5, mode="reduced")).count("\u2588") > 150


def test_full_mode_sprinkles_code_over_the_whole_screen():
    def ink(c: Canvas) -> int:
        return sum(cell[0] != " " for row in c.cells for cell in row)

    full = ink(frame(t=0.1, rows=rows_at(0.1)))
    assert full > ink(frame(t=0.1, mode="reduced", rows=rows_at(0.1))) + 20


@pytest.mark.parametrize(
    "size", [(1, 1), (20, 5), (40, 12), (60, 10), (68, 20), (95, 25), (300, 80)]
)
@pytest.mark.parametrize("mode", ["full", "reduced", "off"])
def test_any_window_size_draws_without_error(size, mode):
    for t in (0.0, 0.3, 1.0, 2.5):
        c = frame(*size, t=t, mode=mode, rows=rows_at(t))
        assert (c.w, c.h) == size
    assert Screen(FakeTerm(*size)).frame(c) is not None


def test_the_mascot_stands_on_the_ground_and_wakes():
    shut = frame(t=0.7, rows=rows_at(0.7)).cells
    awake = frame(t=2.4, rows=rows_at(2.4)).cells
    assert shut != awake
    lay = intro.layout(120, 34, 6)
    assert text_of(frame(t=2.4)).split("\n")[lay.y0 + 9].strip().startswith("\u2580")  # its shadow


# ---------- the mascot data ----------


def test_the_mascot_frames_are_clean_pixels():
    assert len(mascot.WAKE) == 23 and (mascot.WIDE, mascot.HIGH) == (20, 10)
    assert all(len(f) == 10 and all(len(r) == 20 for r in f) for f in mascot.WAKE)
    tile = {(244, 241, 232), (243, 239, 230), (228, 223, 211), (20, 20, 20)}
    pixels = {p for f in mascot.WAKE for r in f for cell in r for p in cell}
    assert None in pixels and mascot.CHARCOAL in pixels and not pixels & tile
    assert mascot.OPEN is mascot.WAKE[-1] and mascot.BLINK != mascot.OPEN
    assert mascot.WAKE[0] != mascot.OPEN  # shut, then open


def test_the_mascot_asset_is_small():
    assert mascot.ASSET.stat().st_size < 4096


# ---------- boot rows and their words ----------


def test_rows_follow_the_plan_and_read_the_state_first():
    main = Boot(
        [Planned("config", len), Planned("vault", len), Planned("home", len)], clock=lambda: 10.0
    )
    warm = Boot([Planned("model", len)], clock=lambda: 10.0)
    main.steps += [Step("config", "en", OK, 60, 9.5), Step("vault", "", RUNNING, 0, 9.8)]
    rows = intro.rows_of(main, 9.0, warm)
    assert [r.label for r in rows] == ["config", "vault", "home", "model"]
    assert [r.state for r in rows] == [OK, RUNNING, PENDING, PENDING]
    assert rows[0].t0 == pytest.approx(0.5) and rows[0].detail == "en" and rows[0].ms == 60
    assert [r.critical for r in rows] == [True, True, True, False]


def test_the_model_row_shows_between_index_and_brain():
    main = Boot([Planned(n, len) for n in ("config", "vault", "home", "index", "brain")])
    warm = Boot([Planned("model", len)])
    assert [r.label for r in intro.rows_of(main, 0.0, warm)] == [
        "config", "vault", "home", "index", "model", "brain"
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("step", "state", "raw", "want"),
    [
        ("home", OK, "1284", "1,284 pages"),
        ("config", OK, "hi", "~/.keepfold/config.yaml \u00b7 hi"),
        ("vault", FAIL, "not_set_up", "no vault yet, /setup"),
        ("vault", WARN, "vault_busy", "vault busy, retrying"),
        ("model", WARN, "not_downloaded", "words only; add meanings in /setup"),
        ("index", SKIPPED, "no_vault", "no vault"),
        ("hub", FAIL, "auth_failed", "auth failed"),
        ("hub", OK, "14 ms", "14 ms"),
        ("model", OK, "bge-small", "bge-small"),
        ("brain", OK, "off", "off"),
    ],
)
def test_detail_keys_become_short_words(step, state, raw, want):
    assert intro_text.detail(step, state, raw) == want


def test_every_boot_detail_key_has_words():
    keys = {
        "config_unreadable",
        "not_joined",
        "not_set_up",
        "vault_busy",
        "no_vault",
        "not_downloaded",
    }
    assert keys <= set(intro_text.DETAILS)
    for label in boot_mod.plan(False) + boot_mod.plan(True):
        assert label.label in intro_text.LABELS


# ---------- the show ----------


class Clock:
    """A fake time that moves only when the code under test sleeps."""

    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Recorder:
    """A screen that keeps every canvas it is shown."""

    def __init__(self, size=(120, 34)):
        self.term = FakeTerm(*size)
        self.canvases: list[Canvas] = []

    def show(self, canvas: Canvas) -> None:
        self.canvases.append(canvas)


class Script:
    """Keys by read number, and a hook that runs on each read (to finish steps on cue)."""

    def __init__(self, at=None, hook=None):
        self.at, self.hook, self.n = at or {}, hook, 0

    def read(self) -> list[str]:
        self.n += 1
        if self.hook:
            self.hook(self.n)
        return list(self.at.get(self.n, ()))

    def close(self) -> None:
        pass


def make_boot(clock, critical=("vault",), done_at=None, others=()):
    """A boot whose steps finish on cue: `done_at` read number, via the Script hook."""
    plan = [Planned("config", len)] + [Planned(n, len) for n in critical]
    plan += [Planned(n, len, critical=False) for n in others]
    b = Boot(plan, clock=clock)
    b.steps.append(Step("config", "en", OK, 20, 0.0))
    for p in plan[1:]:
        b.steps.append(Step(p.label, state=RUNNING, started=0.0))

    def hook(n):
        if done_at is not None and n >= done_at:
            for s in b.steps:
                if s.label in critical:
                    s.state, s.detail, s.ms = OK, "current", 30

    return b, hook


def play(boot, keys, mode="full", joined=False, screen=None, **kw):
    screen = screen or Recorder()
    out = intro.play(screen, keys, boot, joined=joined, mode=mode, sleep=boot.clock.sleep, **kw)
    return out, screen


def test_the_intro_plays_at_least_its_minimum_then_folds_and_stops_on_the_flash():
    clock = Clock()
    b, hook = make_boot(clock, done_at=1)
    out, screen = play(b, Script(hook=hook))
    shown = len(screen.canvases)
    assert out == "" and shown >= boot_mod.INTRO_MIN * 60  # 1.6 s of frames, then the fold
    flash = screen.canvases[-1]
    assert [c for row in flash.cells for c in row if c is not BLANK and c[1] != EYE] == []
    assert sum(c is not BLANK for row in flash.cells for c in row) == flash.w  # one crease row


def test_a_key_skips_the_show_but_still_waits_for_the_critical_step():
    clock = Clock()
    b, hook = make_boot(clock, done_at=200)
    keys = Script({3: ["ENTER"]}, hook)
    out, screen = play(b, keys, mode="reduced")
    assert keys.n >= 200  # the key came at read 3, the step finished at read 200
    assert out == ""
    # with nothing left to wait for, the key ends the show at once, long before INTRO_MIN
    clock2 = Clock()
    b2, hook2 = make_boot(clock2, done_at=1)
    keys2 = Script({3: ["x"]}, hook2)
    out2, _ = play(b2, keys2, mode="reduced")
    assert keys2.n < 20 and out2 == "x"


def test_without_a_key_the_minimum_holds_even_when_start_up_is_done():
    clock = Clock()
    b, hook = make_boot(clock, done_at=1)
    keys = Script(hook=hook)
    play(b, keys, mode="reduced")
    assert keys.n / 60 >= boot_mod.INTRO_MIN


def test_the_motion_off_intro_ends_as_soon_as_start_up_is_done():
    clock = Clock()
    b, hook = make_boot(clock, done_at=30)
    keys = Script(hook=hook)
    _, screen = play(b, keys, mode="off")
    assert keys.n == 30
    assert text_of(screen.canvases[0]).count("\u2588") > 150  # the whole logo from the first frame


def test_typed_letters_are_returned_in_order_even_those_typed_during_the_fold():
    clock = Clock()
    b, hook = make_boot(clock, done_at=1)
    keys = Script({2: ["h", "i"], 5: [" "], 9: ["\u00e9", "ENTER", "UP", "F2", "!"]}, hook)
    out, _ = play(b, keys)
    assert out == "hi \u00e9!"


def test_ctrl_c_raises():
    clock = Clock()
    b, hook = make_boot(clock)
    with pytest.raises(KeyboardInterrupt):
        play(b, Script({4: ["C-C"]}, hook))


def test_the_hard_cap_ends_it_with_the_steps_still_running():
    for joined, cap in ((False, boot_mod.CAP_LOCAL), (True, boot_mod.CAP_JOINED)):
        clock = Clock()
        b, hook = make_boot(clock)  # the critical step never finishes
        keys = Script(hook=hook)
        play(b, keys, mode="off", joined=joined)
        assert cap * 60 - 2 <= keys.n <= cap * 60 + 3


def test_steps_past_the_critical_ones_never_hold_the_intro():
    clock = Clock()
    b, hook = make_boot(clock, done_at=1, others=("index", "brain"))
    keys = Script(hook=hook)
    out, screen = play(b, keys)
    assert keys.n < 150 and "search index" in text_of(screen.canvases[0]) + "".join(
        text_of(c) for c in screen.canvases[:200]
    )


def test_the_percentage_on_screen_never_goes_down_and_ends_whole():
    clock = Clock()
    b, hook = make_boot(clock, critical=("vault", "home"), done_at=120)
    _, screen = play(b, Script(hook=hook), mode="off")
    shown = [int(m.group(1)) for c in screen.canvases if (m := re.search(r"(\d+)%", text_of(c)))]
    assert shown == sorted(shown) and shown[0] < 100 and shown[-1] == 100


def test_the_motion_setting_sets_how_long_the_fold_takes():
    counts = {}
    for mode in ("full", "reduced", "off"):
        clock = Clock()
        b, hook = make_boot(clock, done_at=1)
        _, screen = play(b, Script({2: ["x"]}, hook), mode=mode)
        counts[mode] = len(screen.canvases)
    assert counts["full"] > counts["reduced"] > counts["off"]


def test_play_writes_one_synchronized_frame_per_change_through_a_real_screen():
    clock = Clock()
    b, hook = make_boot(clock, done_at=1)
    term = FakeTerm(100, 30)
    screen = Screen(term)
    play(b, Script({2: ["x"]}, hook), mode="full", screen=screen)
    assert all(w.startswith("\x1b[?2026h") and w.endswith("\x1b[?2026l") for w in term.writes)
    assert len(term.writes) > 5


# ---------- the fold ----------


def sample() -> Canvas:
    c = frame(w=100, h=30, t=2.5, rows=rows_at(2.5))
    c.band(0, (1, 2, 3))
    return c


def non_blank_rows(c: Canvas) -> list[int]:
    return [y for y, row in enumerate(c.cells) if any(cell[0] != " " for cell in row)]


def test_fold_in_starts_whole_and_ends_on_the_eye_white_flash():
    c = sample()
    assert fold.fold_in(c, 0.0).cells == c.cells
    end = fold.fold_in(c, 1.0)
    mid = round((c.h - 1) / 2)
    assert non_blank_rows(end) == [mid]
    assert all(cell[0] == "\u2501" and cell[1] == EYE for cell in end.cells[mid])


def test_fold_in_halfway_squashes_toward_the_crease_with_a_line():
    c = sample()
    half = fold.fold_in(c, 0.5)
    assert (half.w, half.h) == (c.w, c.h)
    assert half.cells != c.cells and len(non_blank_rows(half)) < len(non_blank_rows(c))
    mid = round((c.h - 1) / 2)
    assert "\u2501" in "".join(cell[0] for cell in half.cells[mid])
    assert (
        0 not in non_blank_rows(half) or half.cells[0] != c.cells[0]
    )  # the top row is gone or darker


def test_unfold_starts_flat_on_the_crease_and_ends_as_the_screen_itself():
    c = sample()
    start = fold.unfold(c, 0.0)
    assert len(non_blank_rows(start)) <= 3
    mid = round((c.h - 1) / 2)
    assert "\u2501" * c.w in "".join(cell[0] for cell in start.cells[mid])
    assert fold.unfold(c, 1.0).cells == c.cells
    half = fold.unfold(c, 0.5)
    assert (half.w, half.h) == (c.w, c.h) and half.cells != c.cells
    assert len(non_blank_rows(fold.unfold(c, 0.2))) < len(non_blank_rows(half))


def test_the_crease_cools_as_the_screen_opens():
    c = sample()
    mid = round((c.h - 1) / 2)
    first = fold.unfold(c, 0.05).cells[mid][c.w // 2][1]
    later = fold.unfold(c, 0.45).cells[mid][c.w // 2][1]
    assert first != later and first != CREASE


def test_fold_times_add_up():
    assert abs(fold.FOLD_S - (fold.FOLD_IN_S + fold.FLASH_S + fold.UNFOLD_S)) < 1e-9
    assert fold.FOLD_IN_S == 0.25 and fold.FOLD_S < 0.6


def test_the_quit_fold_runs_a_quarter_second_and_scales_with_motion():
    shown = {}
    for mode in ("full", "reduced", "off"):
        screen, clock = Recorder(), Clock()
        fold.out(screen, sample, mode, clock=clock, sleep=clock.sleep)
        shown[mode] = len(screen.canvases)
    assert shown["off"] == 0
    assert shown["full"] == pytest.approx(0.25 * 60, abs=2)  # a frame every sixtieth of a second
    assert shown["reduced"] < shown["full"]
    screen = Recorder()
    clock = Clock()
    fold.out(screen, sample, "full", clock=clock, sleep=clock.sleep)
    assert screen.canvases[0].cells == sample().cells


# ---------- speed ----------


def mean_frame_seconds(w: int, h: int, frames: int) -> float:
    """Build and render `frames` intro frames (the flight and the wait) and average them."""
    screen = Screen(FakeTerm(w, h))
    intro.plan(w, h, len(LOCAL))  # the fragment plan is built once per window size, not per frame
    times = []
    for i in range(frames):
        t = 0.2 + i * 3.0 / frames
        t0 = time.perf_counter()
        screen.frame(intro.frame(w, h, t, rows_at(t), 0.4, mode="full", joined=False))
        times.append(time.perf_counter() - t0)
    return statistics.mean(times)


def test_a_150x40_frame_builds_and_renders_in_a_fraction_of_a_sixtieth_of_a_second():
    assert mean_frame_seconds(150, 40, 60) < 0.025  # the strict 8 ms bar is the perf test's


@pytest.mark.perf
def test_a_150x40_frame_averages_under_8_ms():
    assert mean_frame_seconds(150, 40, 300) < 0.008
