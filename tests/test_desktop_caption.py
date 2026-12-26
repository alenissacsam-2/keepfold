"""The caption tint, the page's sky bridge and the two windows' creation options (ctypes and
pywebview mocked: no window opens, no real settings file is touched)."""

from __future__ import annotations

import ctypes
import sys
import threading
import types

import pytest

from keepfold.app.desktop import caption, entry, settings


@pytest.fixture
def state(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "state_file", lambda: tmp_path / "desktop.json")
    return tmp_path


class FakeDwm:
    def __init__(self, hr=0):
        self.calls, self.hr = [], hr

    def DwmSetWindowAttribute(self, hwnd, attr, ref, size):  # noqa: N802
        self.calls.append((hwnd, attr, ref._obj.value))
        return self.hr


def fake_windll(monkeypatch, dwm):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(dwmapi=dwm), raising=False)


def window(handle=42):
    native = types.SimpleNamespace(Handle=types.SimpleNamespace(ToInt32=lambda: handle))
    return types.SimpleNamespace(native=native)


def test_colorref_packs_bgr():
    assert caption.colorref("#FBF2E9") == 0x00E9F2FB
    assert caption.colorref("#111014") == 0x00141011


@pytest.mark.parametrize("bad", ["noon", "", None, "night;x", 3, ["day"], b"day"])
def test_sky_rejects_anything_but_the_four_phases(state, bad):
    dwm = FakeDwm()
    api = caption.SkyApi(lambda: window())
    assert api.sky(bad) is False
    assert not (state / "desktop.json").exists()
    assert dwm.calls == []


def test_sky_tints_caption_and_text_and_saves(state, monkeypatch):
    dwm = FakeDwm()
    fake_windll(monkeypatch, dwm)
    assert caption.SkyApi(lambda: window()).sky("night") is True
    assert dwm.calls == [
        (42, 35, caption.colorref("#111014")),
        (42, 36, caption.colorref("#F4F2F7")),
    ]
    assert settings.load_state()["sky"] == "night"


def test_tint_never_raises(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert caption.tint(window(), "day") is False  # other OS
    dwm = FakeDwm(hr=-1)
    fake_windll(monkeypatch, dwm)
    assert caption.tint(window(), "day") is False  # old build: HRESULT != 0
    assert caption.tint(None, "day") is False  # no window
    assert caption.tint(types.SimpleNamespace(native=None), "day") is False  # no handle yet
    monkeypatch.delattr(ctypes, "windll")
    assert caption.tint(window(), "day") is False  # no windll


class FakeTheme:
    def __init__(self, hr=0):
        self.calls, self.hr = [], hr

    def SetWindowThemeAttribute(self, hwnd, kind, ref, size):  # noqa: N802
        self.calls.append((hwnd, kind, ref._obj.flags, ref._obj.mask, size))
        return self.hr


def test_bare_hides_the_caption_icon_and_title(monkeypatch):
    theme = FakeTheme()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(uxtheme=theme), raising=False)
    assert caption.bare(window()) is True
    # WTA_NONCLIENT with NODRAWCAPTION | NODRAWICON | NOSYSMENU: Windows 11 drew the icon without it
    assert theme.calls == [(42, 1, 0x7, 0x7, 8)]


def test_bare_never_raises(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert caption.bare(window()) is False  # other OS
    monkeypatch.setattr(sys, "platform", "win32")
    refused = types.SimpleNamespace(uxtheme=FakeTheme(hr=-1))
    monkeypatch.setattr(ctypes, "windll", refused, raising=False)
    assert caption.bare(window()) is False  # the theme refused
    assert caption.bare(None) is False  # no window
    monkeypatch.delattr(ctypes, "windll")
    assert caption.bare(window()) is False  # no windll


def test_sky_still_saves_when_the_tint_fails(state, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert caption.SkyApi(lambda: None).sky("dusk") is True
    assert settings.load_state()["sky"] == "dusk"


def test_the_api_has_one_public_callable_and_no_public_attributes():
    public = [n for n in dir(caption.SkyApi(lambda: None)) if not n.startswith("_")]
    assert public == ["sky"]


@pytest.mark.parametrize(
    ("hour", "phase"),
    [(4, "night"), (5, "dawn"), (6, "dawn"), (7, "day"), (16, "day"), (17, "dusk"), (18, "dusk"),
     (19, "night"), (23, "night")],
)  # fmt: skip
def test_hour_guess(hour, phase):
    assert caption.phase_now(hour) == phase


def test_ground_follows_the_saved_phase_else_the_hour(state, monkeypatch):
    monkeypatch.setattr(caption, "phase_now", lambda hour=None: "dusk")
    assert caption.ground() == "#EDE3EA"  # nothing saved: the guess
    settings.save_state("sky", "night")
    assert caption.ground() == "#111014"
    settings.save_state("sky", "noon")  # a hand-edited file falls back too
    assert caption.ground() == "#EDE3EA"


def test_create_windows_options(state, monkeypatch):
    made = []

    class Ev:
        def __iadd__(self, f):
            return self

    def create(title, url, **kw):
        made.append((title, kw))
        return types.SimpleNamespace(
            events=types.SimpleNamespace(
                **{k: Ev() for k in ("closing", "minimized", "maximized", "restored", "loaded")}
            )
        )

    webview = types.SimpleNamespace(create_window=create, screens=[])
    d = types.SimpleNamespace(
        app=types.SimpleNamespace(token="t"), win=None, box=None,
        closing=None, minimized=None, box_closing=None, sleep_later=lambda w: None,
    )  # fmt: skip
    settings.save_state("sky", "dawn")
    entry._create_windows(d, webview, "http://127.0.0.1:1/x", hidden=True)
    (_, main), (_, box) = made
    assert main["text_select"] is True
    assert main["background_color"] == "#FBF2E9"
    assert [n for n in dir(main["js_api"]) if not n.startswith("_")] == ["sky"]
    assert box["easy_drag"] is False


def test_sky_paints_the_stage_but_saves_the_sky(state, monkeypatch):
    dwm = FakeDwm()
    fake_windll(monkeypatch, dwm)
    api = caption.SkyApi(lambda: window())
    assert api.sky("day", "night") is True
    assert dwm.calls[0] == (42, 35, caption.colorref("#111014"))
    assert caption.saved_phase() == "day"
    assert api.sky("day", "noon") is False


def test_mix_walks_each_channel():
    assert caption.mix("#000000", "#FFFFFF", 0) == "#000000"
    assert caption.mix("#000000", "#FFFFFF", 1) == "#FFFFFF"
    assert caption.mix("#111014", "#F2F7FF", 0.5) == "#82848A"


def captions(dwm):
    return [v for _, attr, v in dwm.calls if attr == caption.DWMWA_CAPTION_COLOR]


def test_a_fade_steps_the_caption_from_its_colour_to_the_new_phase(monkeypatch):
    dwm = FakeDwm()
    fake_windll(monkeypatch, dwm)
    monkeypatch.setattr(caption, "_painted", None)
    caption.tint(window(), "day")
    # a clock the fade's own sleeps advance: a loaded runner sleeps longer than a frame,
    # so real time gives the fade too few steps
    now = [0.0]
    clock = types.SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)
    )
    monkeypatch.setattr(caption, "time", clock)
    t = caption.fade(window(), "night", 0, 120)
    t.join(2)
    steps = captions(dwm)[1:]
    assert steps[-1] == caption.colorref("#111014")
    assert len(steps) >= 3  # in between colours, not a jump
    assert len(set(steps)) >= 3


def test_a_newer_tint_stops_a_running_fade(monkeypatch):
    dwm = FakeDwm()
    fake_windll(monkeypatch, dwm)
    monkeypatch.setattr(caption, "_painted", None)
    caption.tint(window(), "day")
    t = caption.fade(window(), "night", 300, 120)  # still waiting out its delay
    caption.tint(window(), "dawn")
    t.join(2)
    assert captions(dwm)[-1] == caption.colorref("#FBF2E9")  # the fade never painted after it


def test_a_fade_with_nothing_painted_paints_at_once_without_a_delay(monkeypatch):
    dwm = FakeDwm()
    fake_windll(monkeypatch, dwm)
    monkeypatch.setattr(caption, "_painted", None)
    assert caption.fade(window(), "night", 0, 300) is None
    assert captions(dwm) == [caption.colorref("#111014")]


def test_a_fade_with_nothing_painted_still_waits_out_its_delay(monkeypatch):
    dwm = FakeDwm()
    fake_windll(monkeypatch, dwm)
    monkeypatch.setattr(caption, "_painted", None)
    t = caption.fade(window(), "night", 150, 300)
    assert captions(dwm) == []  # the page wash has not reached the bar yet
    t.join(2)
    assert captions(dwm) == [caption.colorref("#111014")]


def test_a_paint_that_lost_its_claim_never_reaches_dwm(monkeypatch):
    dwm = FakeDwm()
    fake_windll(monkeypatch, dwm)
    caption.tint(window(), "day")
    old = caption._claim()
    caption.tint(window(), "dawn")
    before = (list(dwm.calls), caption._painted)
    assert caption._paint(window(), caption.PHASES["night"], old) is False
    assert (dwm.calls, caption._painted) == before


def test_a_tint_landing_during_a_fade_step_ends_the_fade(monkeypatch):
    class TintingDwm(FakeDwm):
        def __init__(self):
            super().__init__()
            self.armed, self.tinter = False, None

        def DwmSetWindowAttribute(self, hwnd, attr, ref, size):  # noqa: N802
            if self.armed:  # the first fade step: a tint arrives mid-call
                self.armed = False
                tinter = threading.Thread(target=caption.tint, args=(window(), "dawn"))
                tinter.start()
                self.tinter = tinter  # published only once started, so join() never races start()
            return super().DwmSetWindowAttribute(hwnd, attr, ref, size)

    dwm = TintingDwm()
    fake_windll(monkeypatch, dwm)
    caption.tint(window(), "day")  # setup paint: not armed, so no tint thread yet
    dwm.armed = True
    t = caption.fade(window(), "night", 0, 400)
    t.join(2)
    dwm.tinter.join(2)
    assert captions(dwm)[-1] == caption.colorref("#FBF2E9")  # the tint is the last paint
    assert caption._painted == caption.PHASES["dawn"]


@pytest.mark.parametrize(
    "delay, ms, faded",
    [
        (120, 400, True),
        (0.0, 300.5, True),
        (None, None, False),
        (5000, 300, False),
        (True, 300, False),
        ("1", 300, False),
        (-1, 300, False),
    ],
)
def test_sky_fades_only_for_two_sane_numbers(state, monkeypatch, delay, ms, faded):
    seen = []
    monkeypatch.setattr(caption, "fade", lambda w, p, d, m: seen.append(("fade", p, d, m)))
    monkeypatch.setattr(caption, "tint", lambda w, p: seen.append(("tint", p)))
    assert caption.SkyApi(lambda: window()).sky("night", None, delay, ms) is True
    assert seen == ([("fade", "night", delay, ms)] if faded else [("tint", "night")])
