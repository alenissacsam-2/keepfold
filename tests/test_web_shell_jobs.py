# ruff: noqa: E501, F811
"""The app shell in the real browser: the job line, gone, the eyes, the mascot and source rules.
Part 2 of 3; the shared setup is in _web_shell_helpers.py."""

import json
import os
import re
import shutil
import subprocess

import pytest
from _web_shell_helpers import (  # noqa: F401  (fixtures)
    FIRST_POLL,
    FOCUSED,
    LAB,
    MOVING,
    READY,
    ROOT,
    SECTION_IDS,
    SRC,
    STUB,
    TOASTS,
    _job,
    _web_sections,
    click,
    ev,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from browser_harness import BROWSER_ENV
from test_app import (  # noqa: F401  (a fixture)
    call,
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home", "fakes")


JOBLINE = """(() => { const l = document.querySelector('#jobline'); const b = l.getBoundingClientRect();
  return { state: l.dataset.state, name: l.querySelector('#job-name').textContent, line: l.querySelector('#job-line').textContent,
    time: l.querySelector('#job-time').textContent, cancel: !l.querySelector('#job-cancel').hidden, det: l.hasAttribute('data-determinate'),
    f: l.style.getPropertyValue('--f'), bar: !!l.querySelector('.job-bar'), w: b.width, torn: !!l.querySelector('.job-fail'),
    role: l.getAttribute('role'), live: l.getAttribute('aria-live') }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_job_line_shows_running_stepped_ended_and_failed_jobs_from_the_job_route(tmp_path, url):
    look = (
        "document.dispatchEvent(new Event('visibilitychange'))"  # the 'look now' a shown page does
    )

    def stub(body, then=""):  # an answer for /api/job (no value of its own)
        return {"op": "eval", "js": f"window.__stub['/api/job'] = {body}; {then}; 0", "skip": True}

    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            FIRST_POLL,
            wait(1000),
            ev(JOBLINE),  # nothing running: a live region that is not visible
            stub(_job(), look),
            until("document.querySelector('#jobline').dataset.state === 'running'"),
            ev(JOBLINE),
            stub(
                _job(
                    progress={
                        "step": 3,
                        "steps": 5,
                        "label": "checking titles",
                        "done": 42,
                        "total": 100,
                        "pct": 42,
                        "overall": 48,
                        "eta_s": 130,
                    }
                )
            ),
            until("document.querySelector('#jobline').hasAttribute('data-determinate')", 3000),
            ev(JOBLINE),
            stub(_job(running=False, cancellable=False, result={"ok": True}, seconds=9)),
            until("document.querySelector('#jobline').dataset.state === 'ok'", 3000),
            ev(JOBLINE),
            ev(TOASTS),
            # from here the line's states are recorded (each state it left): leaving takes ok to idle once, never through an idle frame and back
            {
                "op": "eval",
                "js": "window.__left = []; new MutationObserver((rs) => rs.forEach((r) => window.__left.push(r.oldValue))).observe(document.querySelector('#jobline'), { attributes: true, attributeFilter: ['data-state'], attributeOldValue: true }); 0",
                "skip": True,
            },
            until("document.querySelector('#jobline').dataset.state === 'idle'", 11000),
            {"op": "eval", "js": "window.__left_end = window.__left.slice(); 0", "skip": True},
            ev(JOBLINE),
            # a running job fails: the error shows once as a toast, the line says only "failed" with a torn-edge glyph
            stub(_job(), look),
            until("document.querySelector('#jobline').dataset.state === 'running'"),
            stub(_job(running=False, error="No network.", seconds=2)),
            until("document.querySelector('#jobline').dataset.state === 'bad'", 3000),
            ev(JOBLINE),
            wait(300),
            ev("[...document.querySelectorAll('[role=alert]')].map((e) => e.textContent)"),
            ev("getComputedStyle(document.querySelector('#job-name')).color"),
            # a stopped job names what it needs
            stub(_job(), look),
            until("document.querySelector('#jobline').dataset.state === 'running'"),
            stub(_job(running=False, result={"need": "embed"})),
            until("document.querySelector('#jobline').dataset.state === 'ended'", 3000),
            ev("document.querySelector('#job-name').textContent"),
            # Cancel posts to /api/job/cancel; a 409 (busy) shows the job this page did not start
            stub(_job(), look),
            until("document.querySelector('#jobline').dataset.state === 'running'"),
            {
                "op": "eval",
                "js": "window.__stub['/api/job/cancel'] = {status: 409, json: {error: 'Wait: Importing new history is still running.'}}; 0",
                "skip": True,
            },
            {
                "op": "eval",
                "js": "document.querySelector('#job-cancel').click(); 0",
                "skip": True,
            },  # a click by point lands on the error toast when the page is short
            wait(800),
            ev(
                "[window.__calls.filter((c) => c === 'POST /api/job/cancel').length, window.__calls.filter((c) => c === 'GET /api/job').length > 3]"
            ),
            ev(
                TOASTS
                + ".concat([...document.querySelectorAll('[role=alert]')].map((e) => e.textContent))"
            ),
            ev("window.__left_end"),  # the line's states between the job ending and its exit
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert v[1]["state"] == "idle" and v[1]["name"] == "Nothing running." and v[1]["w"] == 1
    assert (v[1]["role"], v[1]["live"]) == ("status", "polite")
    assert (
        v[3]["state"] == "running"
        and v[3]["name"] == "Indexing your notes"
        and v[3]["line"] == "note 3"
    )
    assert (
        v[3]["time"] == "4 s"
        and v[3]["cancel"] is True
        and v[3]["bar"] is True
        and v[3]["det"] is False
        and v[3]["w"] > 300
    )
    assert v[5]["line"] == "Step 3 of 5, checking titles, 42%, about 2 min left"
    assert v[5]["det"] is True and v[5]["f"] == "0.48"
    assert (
        v[7]["state"] == "ok"
        and v[7]["name"] == "Indexing your notes: done"
        and v[7]["time"] == "9 s"
    )
    assert v[7]["cancel"] is False and v[7]["bar"] is False and v[8] == []
    assert v[10]["state"] == "idle" and v[10]["name"] == "Nothing running."  # 8 s after it ended
    assert v[-1] == ["ok"], v[
        -1
    ]  # ok to idle in one step: no idle frame between the job's end and the line's exit
    assert (
        v[13]["state"] == "bad"
        and v[13]["name"] == "Indexing your notes: failed"
        and v[13]["torn"] is True
    )
    assert v[14] == ["No network."]  # shown once, by the toast
    assert v[15].startswith("rgb(23, 21, 28)")  # ink, never red
    assert v[18] == "Indexing your notes: stopped: needs the search model"
    assert v[20] == [1, True]
    assert v[21][0] == "Wait: Importing new history is still running."  # the refusal, as an alert
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_stepped_job_fill_moves_by_scalex_of_its_fraction(tmp_path, url):
    """(test_motion.py::test_a_progress_fill_moves_with_scalex; the press and toast-slide tests are dropped, the design owns motion now): a
    stepped job's bar is scaleX(--f), read as the computed matrix: the fraction on its x scale, nothing on y, no move."""
    look = "document.dispatchEvent(new Event('visibilitychange'))"
    fill = "(() => { const l = document.querySelector('#jobline'); const m = new DOMMatrix(getComputedStyle(l.querySelector('.job-bar'), '::after').transform); return [getComputedStyle(l.querySelector('.job-bar'), '::after').transform, m.a, m.d, m.e, l.style.getPropertyValue('--f')]; })()"

    def step(overall):
        return {
            "op": "eval",
            "js": "window.__stub['/api/job'] = "
            + _job(
                progress={
                    "step": 1,
                    "steps": 2,
                    "label": "reading",
                    "done": overall,
                    "total": 100,
                    "pct": overall,
                    "overall": overall,
                }
            )
            + "; 0",
            "skip": True,
        }

    out = run_page(
        tmp_path,
        url + "#status",
        [
            # a look that the first poll was still answering is only noted (pollAgain), so ask again until the line has the stepped job; the fill is
            # then read only once its bar exists (a read of a line that is still idle threw on a loaded runner)
            READY,
            FIRST_POLL,
            step(48),
            {"op": "eval", "js": look, "skip": True},
            until(
                "("
                + look
                + ", document.querySelector('#jobline').hasAttribute('data-determinate') && !!document.querySelector('#jobline .job-bar'))",
                10000,
            ),
            ev(fill),
            step(100),
            until(
                "document.querySelector('#jobline').style.getPropertyValue('--f') === '1' && !!document.querySelector('#jobline .job-bar')",
                10000,
            ),
            ev(fill),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert v[2] == ["matrix(0.48, 0, 0, 1, 0, 0)", 0.48, 1, 0, "0.48"]
    assert v[4][1:4] == [1, 1, 0] and v[4][4] == "1"
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_job_that_was_cancelled_reads_cancelled_and_is_not_an_error(tmp_path, url):
    """(test_app_js.py::test_a_command_that_failed_shows_as_failed): a result {ok: false, cancelled: true} reads "<job>: cancelled": the
    line is ended, not failed, and no error toast says otherwise."""
    look = "document.dispatchEvent(new Event('visibilitychange'))"

    def stub(body, then=""):
        return {"op": "eval", "js": f"window.__stub['/api/job'] = {body}; {then}; 0", "skip": True}

    out = run_page(
        tmp_path,
        url + "#status",
        [
            # a look sent while the page's first poll is in flight is dropped by design (initial polls do not queue), so each wait asks again
            # until the line has the state (a macOS and a Windows runner lost the one look and sat idle)
            READY,
            FIRST_POLL,
            stub(_job()),
            until(
                "(" + look + ", document.querySelector('#jobline').dataset.state === 'running')",
                10000,
            ),
            stub(_job(running=False, cancellable=False, result={"ok": False, "cancelled": True})),
            until(
                "(" + look + ", document.querySelector('#jobline').dataset.state === 'ended')",
                10000,
            ),
            ev(JOBLINE),
            wait(300),
            ev(
                "[...document.querySelectorAll('[role=alert], .toast[data-type=error]')].map((e) => e.textContent).filter((t) => t)"
            ),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert (v[3]["state"], v[3]["name"], v[3]["cancel"], v[3]["torn"]) == (
        "ended",
        "Indexing your notes: cancelled",
        False,
        False,
    )
    assert v[4] == []
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- gone (X1) ----

EYES = "document.querySelector('[data-eyes] svg').dataset.state"


INERT = "['.ks-chrome', '.ks-wrap > div:not(.gone-bar)', '#jobline'].map((s) => document.querySelector(s).inert)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_gone_shows_the_alert_banner_makes_the_shell_inert_closes_dialogs_and_the_eyes_sleep(
    tmp_path, live
):
    base = f"http://127.0.0.1:{live.port}/manage"
    # a wrong key: the banner says so, with how to reopen
    out = run_page(
        tmp_path,
        base + "?t=wrong#status",
        [
            READY,
            until("!!document.querySelector('#gone')"),
            ev(
                "[document.querySelector('#gone').getAttribute('role'), document.querySelector('#gone').textContent, document.querySelector('main .ks-wrap').firstElementChild.querySelector('#gone').id]"
            ),
            ev(INERT),
            wait(300),
            ev("document.querySelector('main').inert"),
            ev("getComputedStyle(document.querySelector('.gone-bar')).position"),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[2] == [
        "alert",
        "This page lost its key. " + server.reopen(),
        "gone",
    ]  # at the top of main
    assert v[3] == [
        True,
        True,
        True,
    ]  # sidebar and tab bar, the page and the job line are inert; the banner stays live
    assert v[4] is False
    assert (
        v[5] == "fixed"
    )  # U2-15: the banner lies over the top of the page, so the page below does not move
    # (the browser logs the 401 itself as a network error: an answer, not a script error)
    assert (
        [e for e in out["errors"] if not e.startswith("log network")] == []
        and out["csp"] == []
        and out["styles"] == 0
    )
    # the app stops answering while a dialog is open: it closes, the default words show
    out = run_page(
        tmp_path,
        f"{base}?t={live.token}{LAB}",
        [
            until("!!document.querySelector('#st-confirm')"),
            FIRST_POLL,
            wait(1000),
            click("#st-confirm"),
            until("!!document.querySelector('.dialog')"),
            ev(
                "window.__stub['/api/job'] = 'fail'; document.dispatchEvent(new Event('visibilitychange')); 0"
            ),
            until("!!document.querySelector('#gone')", 3000),
            until_skip("document.querySelector('.dialog') === null", 5000),
            ev(
                "[document.querySelector('.dialog') === null, document.querySelector('#gone').textContent, "
                + EYES
                + "]"
            ),
        ],
        init=[STUB],
    )
    assert out["vals"][4] == [True, "The Keepfold app has stopped. " + server.reopen(), "sleep"]
    # Quit: the confirm, then POST /api/quit, then the banner with its own words, and nothing polls again
    out = run_page(
        tmp_path,
        f"{base}?t={live.token}#settings",
        [
            READY,
            ev("window.__stub['/api/quit'] = {ok: true}; 0"),
            click(".sh-me .sh-set:last-child button"),
            until("!!document.querySelector('.dialog')"),
            FOCUSED,
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, document.activeElement.id, document.activeElement.textContent]"
            ),
            click("#confirm-ok"),
            until("!!document.querySelector('#gone')", 3000),
            wait(600),
            ev(
                "[document.querySelector('#gone').textContent, document.querySelector('.dialog') === null, window.__calls.includes('POST /api/quit')]"
            ),
            ev("window.__calls.filter((c) => c === 'GET /api/job').length"),
            ev("document.dispatchEvent(new Event('visibilitychange')); 0"),
            wait(1200),
            ev("window.__calls.filter((c) => c === 'GET /api/job').length"),
            ev(INERT),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[3] == [
        "Stop Keepfold?",
        "Running jobs are cancelled; your notes folder is not affected.",
        "confirm-ok",
        "Quit",
    ]
    assert v[5] == [
        "The Keepfold app has stopped. You can close this tab. " + server.reopen(),
        True,
        True,
    ]  # and how to reopen it
    assert v[8] == v[6] and v[9] == [True, True, True]  # polling stopped
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the eyes, the save pulse and reduced motion ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_eyes_react_to_real_events_and_a_save_flies_a_slip_to_them(tmp_path, url):
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-save')"),
            ev(EYES),
            click("#st-recall"),
            until(f"{EYES} === 'recall'", 2000),
            click("#st-recall-off"),
            until(f"{EYES} === 'idle'", 2000),
            # the page shows again: the eyes wake
            ev("document.dispatchEvent(new Event('visibilitychange')); 0"),
            until(f"{EYES} === 'wake'", 2000),
            until(f"{EYES} === 'idle'", 3000),
            click("#st-save"),
            until("!!document.querySelector('.slip')", 1500),
            until(f"{EYES} === 'saving'", 3000),
            ev(
                "[document.querySelector('#announce').textContent, !!document.querySelector('.slip'), (document.querySelector('.saved') || {}).textContent]"
            ),
            until(f"{EYES} === 'idle'", 4000),
            until("document.querySelector('.saved') === null", 3000),
            ev("document.querySelector('.slip') === null"),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert (
        v[1] == "idle" and v[12] is True
    )  # the slip is gone again, and the saved mark after 1.5 s
    assert (
        v[9][0] == "Saved" and v[9][2] == "Saved"
    )  # announced, and a check and the word beside the control
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_under_reduced_motion_a_save_pulses_nothing_flies_nothing_and_no_animation_runs(
    tmp_path, url
):
    job = (
        "window.__stub['/api/job'] = " + _job() + ";"
    )  # the page's first answer: no look can be dropped
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-save')"),
            until("document.querySelector('#jobline').dataset.state === 'running'", 8000),
            wait(900),  # the eyes' wake (the page "showed again" to start the job look) is over
            click("#st-save"),
            wait(250),
            ev(
                "[document.querySelector('.slip'), document.querySelector('#announce').textContent, "
                + EYES
                + ", (document.querySelector('.saved') || {}).textContent]"
            ),
            wait(500),
            ev(
                MOVING
                + ".map((a) => (a.animationName || a.transitionProperty) + ' on ' + (a.effect.target.className.baseVal || a.effect.target.className))"
            ),
            ev(
                "[document.querySelector('#jobline').dataset.state, document.querySelector('#jobline').outerHTML.slice(0, 200)]"
            ),
            ev(
                "(() => { const el = document.querySelector('.job-bar'); if (!el) return ['no bar', document.querySelector('#jobline').outerHTML.slice(0, 300), window.__calls.slice(-8)]; const a = getComputedStyle(el, '::after'); const b = el.getBoundingClientRect(); return [a.animationName, Math.round(parseFloat(a.width) / b.width * 100)]; })()"
            ),
            # the eyes are happy for 1 s, then rest
            until(f"{EYES} === 'idle'", 3000),
            click("#st-confirm", "!!document.querySelector('#confirm-ok')"),
            until("!!document.querySelector('#confirm-ok')"),
            wait(800),
            click("#confirm-ok"),
            wait(900),
            ev(MOVING + ".length"),
            ev("matchMedia('(prefers-reduced-motion: reduce)').matches"),
        ],
        init=[STUB, job],
        reduced=True,
        limit=150,
    )
    v = out["vals"]
    assert v[2][0] is None and v[2][2] == "saving"  # no slip flies; the eyes switch to happy
    assert v[2][1] == "Saved" and v[2][3] == "Saved"
    assert v[3] == [], v[3]  # document.getAnimations() is empty after a save
    assert v[4][0] == "running" and v[5] == ["none", 30]  # the job-line sweep is a static 30 % bar
    assert v[8] == 0 and v[9] is True  # still none after a confirm dialog opened and closed
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the mascot in the dark ----

OUTLINE = """(() => {
  const w = (host) => { const s = host.querySelector('.mascot[data-crop=full]'); const ink = [...s.querySelectorAll('path')].filter((p) => getComputedStyle(p).fill === 'rgb(20, 20, 20)');
    const c = getComputedStyle(ink[0]); const sh = getComputedStyle(s.querySelector('ellipse'));
    const eyes = host.querySelector('.mascot[data-crop=eyes]');
    return { n: ink.length, stroke: c.stroke, width: c.strokeWidth, ve: c.vectorEffect, shadow: sh.stroke,
      eyes: [...eyes.querySelectorAll('*')].map((e) => getComputedStyle(e).stroke).filter((v) => v === 'rgb(185, 177, 161)') }; };
  const [light, dark] = document.querySelectorAll('.mk-panel');
  return { light: w(light), dark: w(dark) }; })()"""


GRAB = """(() => { const s = document.querySelector('.mk-panel .mascot[data-crop=full]').cloneNode(true); window.__clone = s; return 1; })()"""


CLONE_IN = """(sel) => { const h = document.createElement('div'); if (sel) h.className = sel; h.append(window.__clone.cloneNode(true)); document.querySelector('#root').append(h);
  const p = [...h.querySelectorAll('path')].find((p) => getComputedStyle(p).fill === 'rgb(20, 20, 20)'); return getComputedStyle(p).stroke; }"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_full_body_mascot_gets_a_crease_outline_in_dark_and_on_the_stage_never_in_light(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + "#mascot",
        [
            until("!!document.querySelector('.mk-story .mascot')"),
            ev(OUTLINE),
            ev(GRAB),
            ev(f"({CLONE_IN})('')"),  # a theme-less page in the light scheme: none
            ev("document.documentElement.dataset.theme = 'dark'; 0"),
            ev(f"({CLONE_IN})('')"),  # the explicit dark block
            ev("document.documentElement.dataset.theme = 'light'; 0"),
            {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "dark"}]},
            wait(300),
            ev(f"({CLONE_IN})('')"),  # the system says dark but the user chose light: none
            ev("delete document.documentElement.dataset.theme; 0"),
            wait(200),
            ev(f"({CLONE_IN})('')"),  # the system-dark block
            ev("document.documentElement.dataset.theme = 'light'; 0"),
            ev(f"({CLONE_IN})('stage')"),  # the brain stage is dark in either theme
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert v[1]["light"]["stroke"] == "none" and v[1]["light"]["n"] > 2  # the light theme has none
    d = v[1]["dark"]
    assert (
        d["stroke"] == "rgb(185, 177, 161)"
        and d["width"] == "1.5px"
        and d["ve"] == "non-scaling-stroke"
    )  # #b9b1a1
    assert (
        d["n"] > 2 and d["shadow"] == "none" and d["eyes"] == []
    )  # body and legs; not the shadow, not the eyes-only crop
    assert v[3] == "none"  # a theme-less page in the light scheme
    assert v[5] == "rgb(185, 177, 161)"  # the explicit dark block
    assert v[7] == "none"  # the system says dark but the user chose light
    assert v[9] == "rgb(185, 177, 161)"  # the system-dark block
    assert v[11] == "rgb(185, 177, 161)"  # .stage, in any theme
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the files (no browser) ----


def test_route_ids_are_the_sixteen_section_ids_in_the_same_order():
    assert _web_sections() == SECTION_IDS
    # every id has a title and a lede in sections.ts
    src = (SRC / "sections.ts").read_text(encoding="utf-8")
    for s in _web_sections():
        assert re.search(rf"\b{s}: \{{ title: (?:t\()?'", src), s
    assert len(re.findall(r"\n\s+\w+: \{ title: (?:t\()?'([^']+)'", src)) == 16


def test_the_three_libraries_are_pinned_exactly_and_nothing_else_was_added():
    pkg = json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))
    assert pkg["dependencies"] == {
        "@base-ui/react": "1.9.0",
        "@number-flow/react": "0.6.2",  # animated counts; checked 23 Dec: MIT, no install script
        "cmdk": "1.1.1",
        "lucide-react": "1.89.0",  # cmdk:'s palette
        "motion": "15.0.2",
        "react": "19.3.1",
        "react-dom": "19.3.1",
    }
    assert sorted(pkg["devDependencies"]) == [
        "@fontsource-variable/anek-devanagari",
        "@fontsource-variable/anek-malayalam",
        "@fontsource-variable/mona-sans",
        "@tailwindcss/vite",
        "@types/react",
        "@types/react-dom",
        "@vitejs/plugin-react",
        "tailwindcss",
        "typescript",
        "vite",
    ]
    lock = json.loads((ROOT / "web" / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    for name, ver in (
        ("@base-ui/react", "1.9.0"),
        ("cmdk", "1.1.1"),
        ("lucide-react", "1.89.0"),
        ("motion", "15.0.2"),
        ("@number-flow/react", "0.6.2"),
        ("number-flow", "0.6.2"),
    ):
        assert lock[f"node_modules/{name}"]["version"] == ver
        assert lock[f"node_modules/{name}"]["integrity"].startswith("sha512-")
    # no new package runs a script when it is installed (npm ci --ignore-scripts stays the rule)
    new = {
        "@base-ui/react",
        "@base-ui/utils",
        "@floating-ui/core",
        "@floating-ui/dom",
        "@floating-ui/react-dom",
        "@floating-ui/utils",
        "framer-motion",
        "lucide-react",
        "motion",
        "motion-dom",
        "motion-utils",
        "reselect",
        "use-sync-external-store",
        "@babel/runtime",
        "cmdk",
        "@radix-ui/react-dialog",
        "react-remove-scroll",
        "react-style-singleton",
        "get-nonce",
        "use-sidecar",
        "use-callback-ref",
        "react-remove-scroll-bar",
        "@number-flow/react",
        "number-flow",
        "esm-env",
    }
    assert not [n for n in new if lock[f"node_modules/{n}"].get("hasInstallScript")]


def test_the_source_keeps_the_csp_and_library_rules_and_the_words_rules():
    files = {p.name: p.read_text(encoding="utf-8") for p in sorted(SRC.glob("*.ts*"))}
    for name, text in files.items():
        assert "dangerouslySetInnerHTML" not in text and "innerHTML" not in text, name
        assert not re.search(r"setAttribute\(\s*['\"`]style|\bstyle=\"|\bstyle='", text), (
            name
        )  # a style prop is CSSOM; a string is not
        assert not re.search(
            r"import \* as \w+ from 'lucide-react'|DynamicIcon|lucide-react/dynamic", text
        ), name  # per-icon named imports
        assert "popLayout" not in text and "AnimateView" not in text, (
            name
        )  # both inject a style element
        assert not re.search(r"\bmotion\.\w+", text), (
            name
        )  # `m` through LazyMotion, never the full `motion.*`
        assert not re.search(r"[→›»]", text), (
            name
        )  # no arrow on a button, no meta string with arrows
    assert "<CSPProvider disableStyleElements>" in files["main.tsx"]
    assert "<LazyMotion features={domMax} strict>" in files["main.tsx"]
    css = (SRC / "base.css").read_text(encoding="utf-8")
    assert (
        "text-transform" not in css and "letter-spacing" not in css
    )  # sentence case, no tracked eyebrows
    assert "text-transform" not in (SRC / "shell" / "shell.css").read_text(encoding="utf-8")
    assert "text-transform" not in (SRC / "kit" / "kit.css").read_text(encoding="utf-8")
    # the frame (rail) tokens: light in @theme, a deeper frame in the one night set, a system colour when forced
    theme = (SRC / "shell" / "tokens.css").read_text(encoding="utf-8")
    assert theme.count("--color-rail:") == 3 and theme.count("--color-rail-text:") == 3
    assert "--color-rail: #141414" in theme and "--color-rail-text: #f6f2ea" in theme
    assert (
        theme.count("--color-rail: #0c0c0b") == 1 and theme.count("--color-rail-text: #f1ece2") == 1
    )  # the night set is said once and applied twice (the class rule, the system rule)
    assert theme.count("@apply kf-night;") == 2
    # the one fetch is api.ts's, and the key stays a header (never in an address)
    assert [n for n, t in files.items() if re.search(r"\bfetch\(", t)] == [
        "api.ts",
        "capture.ts",
    ]  # capture.ts: Quick capture's own raw fetch, as capture.js had (no React store)
    assert "X-Keepfold-Token" in files["api.ts"] and not re.search(
        r"\?t=\$\{|\+ ?T\b", files["api.ts"]
    )


def test_the_built_css_has_the_scrollbar_rules_the_dark_outline_and_the_rail_tokens():
    css = (server.WEB / "next.css").read_text(encoding="utf-8")
    assert ".base-ui-disable-scrollbar{scrollbar-width:none}" in css
    assert ".base-ui-disable-scrollbar::-webkit-scrollbar{display:none}" in css
    outline = re.findall(
        r"([^{}]*)\{stroke:(?:#b9b1a1|var\(--mk-crease\));stroke-width:1\.5px;vector-effect:non-scaling-stroke\}",
        css,
    )
    assert (
        len(outline) == 3
        and "[data-theme=dark] .mascot[data-crop=full]" in outline[0]
        and ".stage .mascot" in outline[0]
    )
    assert (
        "prefers-color-scheme:dark" in css[: css.index(outline[1])][-80:]
        and ":root:not([data-theme=light])" in outline[1]
    )
    # the page head's mascot gets the same outline on the night sky, where no theme is chosen
    assert "html[data-sky=night] .ks-mascot .mascot[data-crop=full]" in outline[2]
    assert (
        "--color-rail:#141414" in css
        and "--color-rail-text:#f6f2ea" in css
        and "--color-rail:#0c0c0b" in css
    )
    # no outline anywhere else: light ink and the eyes-only crop carry none; the other rules are the light box's own stone
    # outline (its faces and lid), its flap's, and the night outline on the Home mascot in the page head; the sixth
    # is the Home brain tile's hairline links (.hm-link), a graph line, not a mascot outline
    assert css.count("vector-effect:non-scaling-stroke") == 6
    assert ".hm-link{" in css


@pytest.mark.parametrize("script", ["typecheck"])
def test_npm_typecheck_passes(script):
    npm = shutil.which("npm")
    if npm is None:
        pytest.skip("needs npm")
    if not (ROOT / "web" / "node_modules" / "typescript").is_dir():
        pytest.skip("web/node_modules is absent: run `npm ci --ignore-scripts` in web/ first")
    r = subprocess.run(
        [npm, "run", script],
        cwd=ROOT / "web",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
        env={**BROWSER_ENV, "TMP": os.environ.get("TMP", ""), "TEMP": os.environ.get("TEMP", "")},
    )
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
