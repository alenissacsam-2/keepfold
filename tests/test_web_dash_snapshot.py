# ruff: noqa: E501, F811
"""The dashboard shell in the real browser: the offline snapshot, a11y and reduced motion.
Part 3 of 3; the shared setup is in _web_dash_helpers.py."""

import os
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (fixtures)
    CHIP,
    EYES,
    LOCK,
    OPEN_PAL,
    PAGES,
    READY,
    SEL,
    STUB,
    TABS,
    URL,
    E,
    U,
    _lock_stubs,
    _now_iso,
    _snap,
    clean,
    home_data,
    page,
    run,
    serve,
    type_text,
    url,
)
from _web_shell_helpers import click, ev, key, run_page, until, wait
from a11y_harness import check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

from keepfold import dashboard

pytestmark = pytest.mark.usefixtures("home", "fakes")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_opens_under_the_hash_csp_with_no_request_no_write_controls_and_a_working_shell(
    tmp_path,
):
    f = _snap(tmp_path, home_data(as_of=_now_iso(), day=_now_iso()[:10]))
    out = run(
        tmp_path,
        f,
        [
            READY,
            wait(3600),  # a live page would have polled by now
            E("calls", "window.__calls"),
            E(
                "resources",
                "performance.getEntriesByType('resource').map((r) => r.name).filter((n) => !n.startsWith('data:'))",
            ),
            E(
                "controls",
                "[[...document.querySelectorAll('.ks-side a')].map((a) => a.getAttribute('href')), document.querySelectorAll('#notices .k-btn, .k-chip-icon, .ks-dock, .ks-capture-box').length, [...document.querySelectorAll('.ks-side button')].map((b) => b.getAttribute('aria-label') || b.textContent.trim())]",
            ),
            E("chip", CHIP),
            E("eyes", EYES),
            E("tabs", TABS),
            E(
                "meta",
                "document.querySelector('meta[http-equiv=Content-Security-Policy]').content.slice(0, 40)",
            ),
            click(".ks-side a[href='#brain']"),
            E("sel", SEL),
            E("links", "[...document.querySelectorAll('main a')].length"),
            *OPEN_PAL,
            *type_text("series", settle=False),
            key("Enter", "Enter", 13),
            U("closed", "!document.querySelector('.palette')"),
            E("reader", "document.body.dataset.reader"),
            E("styles", "document.querySelectorAll('style').length"),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert (
        v["calls"] == [] and v["resources"] == []
    )  # zero requests to /api, and none at all: no timers either
    # nothing of the app: every link stays on the page, and there is no lock, no update chip, no dock, no capture box
    hrefs, writes, buttons = v["controls"]
    assert hrefs and all(h.startswith("#") for h in hrefs) and writes == 0
    assert any(b.startswith("Search or do") for b in buttons) and not any(
        "private" in (b or "") for b in buttons
    )
    assert (
        v["chip"] is None
        and v["eyes"] == "idle"
        and v["tabs"][0] == "Home"
        and v["sel"] == "Brain"
        and v["links"] == 0
    )
    assert (
        v["meta"].startswith("default-src 'none'; script-src")
        and v["reader"] == "notes/series"
        and v["styles"] == 1
    )
    assert (
        out["errors"] == [] and out["csp"] == []
    )  # no violation: the hash covers the script and the style


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_snapshot_older_than_12_hours_says_so_and_a_fresh_one_does_not(tmp_path):
    old = _snap(
        tmp_path, home_data(as_of="2026-12-01T10:00:00+05:30", day="2026-12-01"), "old.html"
    )
    fresh = _snap(tmp_path, home_data(as_of=_now_iso(11), day=_now_iso(11)[:10]), "fresh.html")
    out = run(
        tmp_path,
        old,
        [
            READY,
            E("chip", CHIP),
            E("role", "document.querySelector('.ks-state').getAttribute('role')"),
            E(
                "clock",
                "[...document.querySelectorAll('#notices .k-pill')].map((p) => p.title).filter((t) => t.startsWith('Built'))",
            ),
        ],
        init=[STUB],
    )
    assert (
        out["by"]["chip"] == "A snapshot from 1 Dec. Open Keepfold for the live view."
        and out["by"]["role"] == "status"
    )
    assert out["by"]["clock"] == ["Built 1 Dec 2026, 10:00"]
    out = run(tmp_path, fresh, [READY, E("chip", CHIP)], init=[STUB])
    assert out["by"]["chip"] is None


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_loads_the_indic_fonts_only_when_the_text_has_them(tmp_path):
    faces = "[...document.fonts].map((f) => f.family.replace(/\"/g, ''))"
    out = run(
        tmp_path, _snap(tmp_path, home_data(), "en.html"), [READY, E("faces", faces)], init=[STUB]
    )
    assert out["by"]["faces"] == ["Mona Sans", "Mona Sans", "Instrument Serif"]
    hi = home_data(owner={"name": "आशा"}, pages=[{**PAGES[0], "title": "संख्या"}])
    out = run(
        tmp_path,
        _snap(tmp_path, hi, "hi.html"),
        [
            READY,
            U(
                "deva",
                "[...document.fonts].some((f) => f.family.includes('Devanagari') && f.status === 'loaded')",
            ),
            E("faces", faces),
        ],
        init=[STUB],
    )
    assert (
        out["by"]["faces"] == ["Mona Sans", "Mona Sans", "Instrument Serif", "Anek Devanagari"]
        and out["errors"] == []
        and out["csp"] == []
    )
    ml = home_data(owner={"name": "ആശ"})
    out = run(
        tmp_path,
        _snap(tmp_path, ml, "ml.html"),
        [
            READY,
            U(
                "mal",
                "[...document.fonts].some((f) => f.family.includes('Malayalam') && f.status === 'loaded')",
            ),
            E("faces", faces),
        ],
        init=[STUB],
    )
    assert out["by"]["faces"] == ["Mona Sans", "Mona Sans", "Instrument Serif", "Anek Malayalam"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dash_snapshot_hash_is_enforced(tmp_path):
    """The control for the test above: one changed byte in the script and the browser refuses it."""
    f = tmp_path / "tampered.html"
    f.write_text(
        dashboard.render_dash_snapshot(home_data()).replace(
            '<script type="module">', '<script type="module">/* x */', 1
        ),
        encoding="utf-8",
    )
    out = run(
        tmp_path,
        f.as_uri(),
        [wait(800), E("root", "document.getElementById('root').children.length")],
        init=[STUB],
    )
    assert out["by"]["root"] == 0 and any(c.startswith("script-src") for c in out["csp"])


# ---- 7. accessibility (the P2-2 harness) ----

READY_A11Y = "!!document.querySelector('#view-home h1')"


PALETTE_A11Y = "(document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })), !!document.querySelector('.palette'))"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_live_dashboard_passes_the_accessibility_harness(tmp_path, url):
    report = check_a11y(url, tmp_path, ready_js=READY_A11Y)
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dashboard_with_the_palette_open_passes_the_accessibility_harness(tmp_path, url):
    report = check_a11y(url, tmp_path, ready_js=PALETTE_A11Y)
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_passes_the_accessibility_harness_fresh_and_old(tmp_path):
    for name, data in (
        ("fresh.html", home_data(as_of=_now_iso(), day=_now_iso()[:10])),
        ("old.html", home_data(as_of="2026-12-01T10:00:00+05:30", day="2026-12-01")),
    ):
        report = check_a11y(_snap(tmp_path, data, name), tmp_path, ready_js=READY_A11Y)
        assert report["problems"] == [], (name, report["problems"])


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    states = {
        "live-ready": (url + "#home", page(), [READY]),
        "live-loading": (
            url,
            [STUB, serve() + "window.__stub['/api/home'] = () => 'fail';"],
            [until("!!document.querySelector('.ks-state')")],
        ),
        "stale": (
            url,
            page(),
            [
                READY,
                ev("window.__stub['/api/home/version'] = 'fail'; 1"),
                until(f"({CHIP}) !== null", 9000),
            ],
        ),
        "key-expired": (
            url,
            page(),
            [
                READY,
                ev(
                    "window.__stub['/api/home/version'] = { status: 401, json: { error: 'token' } }; 1"
                ),
                until(f"({CHIP}) !== null", 9000),
            ],
        ),
        "update": (
            url,
            [
                STUB,
                serve(
                    version={
                        "v": "v1",
                        "private": False,
                        "update": {"version": "1.2.3", "mode": "installer"},
                    }
                ),
            ],
            [READY, until("!!document.querySelector('#notices .k-btn')", 9000)],
        ),
        "private": (
            url,
            page(),
            [
                READY,
                ev(_lock_stubs() + "1"),
                click(LOCK),
                until(
                    f"document.querySelector(\"{LOCK}\").getAttribute('aria-pressed') === 'true'"
                ),
            ],
        ),
        "palette-empty": (url, page(), [READY, *OPEN_PAL]),
        "palette-results": (url, page(), [READY, *OPEN_PAL, *type_text("limit")]),
        "palette-nomatch": (url, page(), [READY, *OPEN_PAL, *type_text("zzzz")]),
        "snapshot-fresh": (
            _snap(tmp_path, home_data(as_of=_now_iso(), day=_now_iso()[:10]), "sf.html"),
            [STUB],
            [READY],
        ),
        "snapshot-old": (
            _snap(
                tmp_path, home_data(as_of="2026-12-01T10:00:00+05:30", day="2026-12-01"), "so.html"
            ),
            [STUB],
            [READY],
        ),
    }
    schemes = {
        "light": [("prefers-color-scheme", "light"), ("forced-colors", "none")],
        "dark": [("prefers-color-scheme", "dark"), ("forced-colors", "none")],
        "forced": [("prefers-color-scheme", "light"), ("forced-colors", "active")],
    }
    for name, (u, init, pre) in states.items():
        steps = list(pre)
        for scheme, feats in schemes.items():
            for w, h in ((1440, 900), (320, 700)):
                steps += [
                    {"op": "media", "features": [{"name": n, "value": v} for n, v in feats]},
                    {"op": "viewport", "w": w, "h": h},
                    wait(500),
                    {"op": "shot", "path": str(d / f"{name}-{scheme}-{w}.png")},
                ]
        out = run_page(tmp_path, u, steps, init=init)
        assert out["errors"] == [], (name, out["errors"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_loading_chip_state_passes_the_accessibility_harness(tmp_path, live, monkeypatch):
    """/api/home is slow: the header shows the Loading chip and nothing else. (The key-expired chip is the same
    element with other words; a real 401 would put a network error in the harness's log, so it is not run here.)"""
    import threading

    release = threading.Event()
    monkeypatch.setitem(live.get, "/api/home", lambda query: (release.wait(60), {})[1])
    try:
        report = check_a11y(
            URL % (live.port, live.token),
            tmp_path,
            ready_js="!!document.querySelector('.ks-state')",
        )
    finally:
        release.set()
    assert report["problems"] == [], report["problems"]


# ---- 6. scroll-driven motion: present with no preference, none under reduced motion ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_scroll_driven_animation_runs_under_reduced_motion(tmp_path, url):
    scroll_anims = "document.getAnimations().filter((a) => a.timeline && a.timeline.constructor !== DocumentTimeline).length"
    out = run(
        tmp_path,
        url,
        [
            READY,
            wait(300),
            E("on", scroll_anims),
            {"op": "media", "features": [{"name": "prefers-reduced-motion", "value": "reduce"}]},
            wait(400),
            E("off", scroll_anims),
        ],
        init=page(),
    )
    assert (
        out["by"]["off"] == 0
    )  # the shell has no scroll-driven animation to begin with; none may run under reduced motion
    clean(out)
