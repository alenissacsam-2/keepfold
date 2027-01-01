# ruff: noqa: E501, F811
"""The welcome guide in the real browser: when it opens, job lines, mascot, motion and a11y.
Part 5 of 5; the shared setup is in _web_setup_helpers.py."""

import json
import os
import re
from pathlib import Path

import pytest
from _web_setup_helpers import (  # noqa: F401  (fixtures)
    BACK,
    FIRST,
    NEXT,
    OPEN_ALL,
    ROOT,
    SET,
    SRC,
    WELCOME_DONE,
    act,
    base,
    clean,
    job_ended_,
    llm_step,
    page,
    posted,
    sp,
    uw,
    variant,
    wg_init,
    wg_page,
    wg_variant,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    READY,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import fnstub, stub
from a11y_harness import check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_guide_waits_for_another_dialog_and_opens_when_it_closes(tmp_path, url, base):
    """test_app_js.py :1327: the guide does not open over another dialog (a confirm); it opens once that one closes."""
    p = wg_variant(base, vault=1)
    late = "(o) => new Promise((r) => { const t = setInterval(() => { if (window.__go) { clearInterval(t); r({welcome_done: false, vault: false}); } }, 50); })"  # answers once the test lets it: a fixed delay lost the race on a slow runner
    init = [*wg_init(p, SET), fnstub("/api/app/welcome", late)]
    out = run_page(
        tmp_path,
        url + "#shell-story",
        [
            READY,
            until("!!document.querySelector('#st-confirm')", 8000),
            click("#st-confirm"),
            until(DIALOG_OPEN),
            ev("window.__go = true; 0"),
            wait(2200),
            ev("[!!document.querySelector('#welcome'), !!document.querySelector('.dialog')]"),
            key("Escape", "Escape", 27),
            wait(1500),
            ev("[!!document.querySelector('#welcome'), !!document.querySelector('.dialog')]"),
        ],
        init=init,
        limit=150,
    )
    clean(out)
    assert out["vals"][-2:] == [[False, True], [True, False]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_it_opens_by_itself_only_on_a_first_run_not_after_welcome_done_not_with_an_app_connected_and_always_for_hash_welcome(
    tmp_path, url, base
):
    p = wg_variant(base, vault=1)
    con = wg_variant(base, vault=1, connect=1)
    cases = [
        ("first run", p, FIRST, "#setup", True),
        ("welcome_done", p, WELCOME_DONE, "#setup", False),
        ("an app connected", con, FIRST, "#setup", False),
        ("hash", con, WELCOME_DONE, "#welcome", True),
        ("no vault at all", p, {"welcome_done": False, "vault": False}, "#setup", True),
        ("connect skipped", {**p, "connect_skipped": True}, FIRST, "#setup", False),
    ]
    for name, data, welcome, hash_, opens in cases:
        out = page(
            tmp_path,
            url,
            wg_init(data, welcome=welcome),
            [
                wait(1800),
                ev(
                    "[!!document.querySelector('#welcome'), document.querySelector('#wg-title') && document.querySelector('#wg-title').textContent]"
                ),
            ],
            hash_=hash_,
            ready="!!document.querySelector('#step-vault')",
        )
        clean(out)
        assert out["v"][0][0] is opens, name
        if opens:
            assert out["v"][0][1] == "What will you use Keepfold for?", name


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_job_lines_belong_to_their_step_a_refusal_leaves_no_guide_job_and_a_failed_jobs_message_shows_once(
    tmp_path, url, base
):
    """test_app_js.py :1327: a refused vault POST leaves no guide job, so an unrelated job never writes into it; a failed job's message shows once (the toast), the lines
    say only failed, and the picks wait; the guide's own job line is on screen 1 while the picks save, never on screen 2."""
    p = wg_variant(base)  # no vault yet
    unrelated = {
        "job": {
            "name": "Indexing your notes",
            "section": "setup",
            "running": True,
            "cancellable": False,
            "line": "note 3",
            "seconds": 1,
            "error": None,
            "result": None,
            "progress": None,
        }
    }
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(500),
            act(
                "window.__stub['/api/job'] = "
                + json.dumps(unrelated)
                + "; document.dispatchEvent(new Event('visibilitychange')); 0"
            ),
            wait(1200),
            ev(
                "[document.querySelector('#wg-job').textContent, document.querySelector('#job-name').textContent]"
            ),
            ev(posted("/api/setup/intent")),
        ],
        **{"/api/setup/vault": {"status": 400, "json": {"error": "boom /api/setup/vault"}}},
    )
    clean(out)
    assert out["v"][0] == ["", "Indexing your notes"] and out["v"][1] == []
    msg = "That folder is inside Windows' temporary folder. Pick another."
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(1800),
            ev(
                "["
                + TOASTS
                + ", document.querySelector('#job-name').textContent, document.querySelector('#job-line').textContent, document.querySelector('#wg-job').textContent, document.querySelector('#wg-job').classList.contains('bad')]"
            ),
            ev(posted("/api/setup/intent")),
        ],
        stub("/api/job", job_ended_("Setting up the vault", error=msg)),
        **{"/api/setup/vault": {"job": True}},
    )
    clean(out)
    toasts, name, line, wgjob, bad = out["v"][0]
    assert (
        toasts == [msg]
        and name == "Setting up the vault: failed"
        and line == ""
        and wgjob == "Setting up the vault: failed."
        and bad is True
    )
    assert out["v"][1] == []  # the picks wait
    ok = job_ended_("Setting up the vault", result={"ok": True, "vault": "D:\\Notes", "lines": []})
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(1200),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-job').textContent]"
            ),
            wait(1800),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-job').textContent]"
            ),
        ],
        stub("/api/job", ok),
        fnstub("/api/setup/intent", "(o) => new Promise((r) => setTimeout(() => r({}), 1800))"),
        **{"/api/setup/vault": {"job": True}},
    )
    clean(out)
    assert out["v"][0] == ["Step 1 of 4", "Setting up the vault: done."] and out["v"][1] == [
        "Step 2 of 4",
        "",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_last_screen_with_no_app_copies_for_a_web_chat_and_claude_desktop_connected_shows_its_steps(
    tmp_path, url, base
):
    """test_app_js.py :1327 (last part): no AI app connected: the copy for a web chat, which cannot tick; Claude Desktop connected and open: I'll do it says how, and its
    instructions, skill and tip show (WAVE-B 19)."""
    p = wg_variant(base, vault=1, embed=1)
    cn = {
        "packs": [
            {
                "id": "general",
                "sizes": [
                    {
                        "chars": 1500,
                        "text": "About me: a student.",
                        "hash": "a" * 16,
                        "changed": False,
                    }
                ],
            }
        ]
    }
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(300),
            NEXT,
            wait(300),
            NEXT,
            wait(800),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-desc').textContent, document.querySelector('#wg-body').textContent, [...document.querySelectorAll('#wg-body .st-code .k-btn')].map((b) => b.textContent)]"
            ),
        ],
        **{"/api/connect": cn},
    )
    clean(out)
    count, lead, text, buttons = out["v"][0]
    assert (
        (count, lead) == ("Step 4 of 4", "Two prompts in your AI app, then one in a second AI app.")
        and "Paste this at the start of a ChatGPT chat" in text
        and "static copy" not in text
        and "Copy" in buttons
    )
    c = wg_variant(base, vault=1, embed=1, connect=1)
    c["connect"] = [
        {"id": "claude-desktop", "label": "Claude Desktop", "detected": True, "connected": True}
    ]
    out = wg_page(
        tmp_path,
        url,
        c,
        [
            NEXT,
            until_skip(
                "document.querySelector('#wg-body').textContent.includes('Claude Desktop is open. It needs to restart to see Keepfold.') && !!document.querySelector('#wg-body .kr-acts .k-btn')"
            ),
            ev(
                "[document.querySelector('#wg-body').textContent.includes('Claude Desktop is open. It needs to restart to see Keepfold.'), [...document.querySelectorAll('#wg-body .kr-acts .k-btn')].map((b) => b.textContent)]"
            ),
            act("__btn('#wg-body', 'I’ll do it').click(); 0"),
            until_skip(
                "document.querySelector('#wg-body').textContent.includes('Claude Desktop loads Keepfold only when it starts')"
            ),
            ev(
                "[document.querySelector('#wg-body').textContent, [...document.querySelectorAll('#wg-body .k-btn')].map((b) => [b.textContent, b.getAttribute('href')]), document.querySelector('#wg-body .kr-acts').textContent]"
            ),
            NEXT,
            wait(300),
            NEXT,
            wait(800),
            ev("document.querySelector('#wg-desc').textContent"),
        ],
        hash_="#welcome",
        **{"/api/connect/running": {"running": ["claude-desktop"]}},
    )
    clean(out)
    claude = c["claude"]
    assert out["v"][0] == [True, ["Restart Claude Desktop", "I’ll do it"]]
    text, btns, conn = out["v"][1]
    assert (
        "Claude Desktop loads Keepfold only when it starts" in text
        and claude["paste"] in text
        and "Copy instructions" in [b[0] for b in btns]
        and ["Download keepfold-skill.zip", claude["skill_url"]] in btns
    )
    assert (
        "When Claude asks before a Keepfold tool call, choose Always allow, or saving stops at every prompt."
        in text
        and conn == "Connected"
    )
    assert out["v"][2] == "Two prompts in Claude Desktop, then one in a second AI app."


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_gone_closes_the_guide_without_recording_and_the_shell_is_inert(tmp_path, url, base):
    """test_app_js.py :395-459 (the page's inert checks after gone()), for the welcome guide."""
    p = wg_variant(base, vault=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            act(
                "window.__stub['/api/job'] = 'fail'; document.dispatchEvent(new Event('visibilitychange')); 0"
            ),
            uw("!!document.querySelector('#gone')", 4000),
            uw("!document.querySelector('#welcome')", 6000),
            ev(
                "[!!document.querySelector('#welcome'), ['.ks-chrome', '#jobline', '.ks-wrap > div:not(.gone-bar)'].map((s) => !!document.querySelector(s).closest('[inert]')), document.querySelector('#gone').textContent.startsWith('The Keepfold app has stopped.')]"
            ),
            ev(posted("/api/app/welcome")),
        ],
    )
    clean(out)
    assert (
        out["v"][0] == [False, [True, True, True], True] and out["v"][1] == []
    )  # the app is not answering: nothing is recorded


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_mascot_is_whole_beside_the_title_on_every_step_plays_wake_and_saving_and_is_hidden_from_assistive_tech(
    tmp_path, url, base
):
    p = wg_variant(base, vault=1)
    # the wake pose lasts 700 ms from the open: a read after the 500 ms wait, on a loaded runner, comes after it. The poses the mascot
    # showed are recorded as they change, so "wakes on open" is read from what happened, not from when the test looked. The first read
    # is of the pose itself, so the pose's 700 ms timer is held until that read is made (a release lets it end, as it would)
    seen = """(() => { window.__poses = []; const note = () => { const m = document.querySelector('#welcome .mascot'), s = m && m.dataset.state;
      if (s && window.__poses[window.__poses.length - 1] !== s) window.__poses.push(s); };
      new MutationObserver(note).observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-state'] }); })();"""
    hold = """(() => { const real = window.setTimeout, held = []; let open = false;
      window.setTimeout = function (f, ms, ...a) { return ms === 700 ? real.call(this, () => (open ? f(...a) : held.push(() => f(...a))), ms) : real.call(this, f, ms, ...a); };
      window.__endWake = () => { open = true; held.splice(0).forEach((f) => f()); }; })();"""
    M = "(() => { const m = document.querySelector('#welcome .mascot'); return m && [m.dataset.crop, m.dataset.state, m.getAttribute('aria-hidden'), parseFloat(getComputedStyle(m).height), !!m.closest('.wg-top'), !!m.closest('#wg-title')]; })()"
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(M),
            act("window.__endWake()"),
            wait(1200),
            ev(M),
            NEXT,
            wait(500),
            ev(M),
            ev("window.__poses"),
        ],
        seen,
        hold,
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][:3] == ["full", "wake", "true"]
        and v[0][3] == 112
        and v[0][4] is False
        and v[0][5] is True
    )  # 112 px tall beside the title
    assert v[3][:2] == [
        "wake",
        "recall",
    ]  # wakes on open, then rests curious (scanning eyes: step 1)
    assert (
        v[1][1] == "recall" and v[2][0] == "full"
    )  # at rest on step 1; Next to step 2: the same mascot
    out = wg_page(
        tmp_path,
        url,
        p,
        [ev(M), NEXT, wait(120), ev(M), wait(1300), ev(M), NEXT, wait(400), ev(M)],
        cfg={"width": 375},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][0] == "full" and v[0][2] == "true" and v[0][3] == 112 and v[0][4] is False
    )  # whole on a phone too
    assert (
        v[1][1] == "saving" and v[2][1] == "idle" and v[3][0] == "full"
    )  # saving once when step 1 saved the picks; on every step
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(M),
            act("window.__endWake()"),
            wait(300),
            ev(
                "[...document.querySelectorAll('#welcome .mascot *')].every((e) => getComputedStyle(e).animationName === 'none')"
            ),
            ev(
                "document.getAnimations().filter((a) => !/^edge-[tb]$/.test(a.animationName || '') && a.transitionProperty !== 'opacity').length"
            ),  # a 120 ms fade may still run; the scroll-edge fades are driven by the scroll, not the clock
            ev("window.__poses"),
        ],
        seen,
        hold,
        cfg={"reduced": True},
    )
    clean(out)
    assert (
        out["v"][0][1] in ("wake", "idle")
        and out["v"][1] is True
        and out["v"][2] == 0
        and out["v"][3][0] == "wake"
    )  # the poses are static


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_the_open_the_step_slide_the_fold_or_the_close_under_reduced_motion(
    tmp_path, url, base
):
    none = ev(
        "document.getAnimations().filter((a) => !/^edge-[tb]$/.test(a.animationName || '')).flatMap((a) => a.transitionProperty ? [a.transitionProperty] : a.effect ? a.effect.getKeyframes().flatMap((k) => Object.keys(k)).filter((n) => !['offset', 'computedOffset', 'easing', 'composite'].includes(n)) : [a.constructor.name])"
    )  # the scroll-edge fades (edge-t, edge-b) are driven by the scroll and only fade a mask: allowed. It reads the properties animated, not the names: a 120 ms k-fade-in (opacity) is the reduced-motion form of [data-in], and one that began just before a read on a slow runner is no motion; a transform would be
    p = wg_variant(base, vault=1)
    plan = {"rows": [{"change": "add", "label": "X", "file": "C:\\x"}]}
    done = wg_variant(base, vault=1, connect=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            none,
            NEXT,
            wait(400),
            none,
            BACK,
            wait(400),
            none,
            click("#wg-skip"),
            wait(400),
            none,
            click("#step-connect .k-btn[data-variant=primary]"),
            uw(DIALOG_OPEN),
            none,
            act(f"window.__stub['/api/setup'] = {json.dumps(done)}; 0"),
            click("#confirm-ok"),
            wait(1200),
            none,
            ev(
                "[document.querySelector('#step-connect').hasAttribute('data-collapsed'), !!document.querySelector('#welcome'), document.querySelector('.wg-slide')]"
            ),
        ],
        stub("/api/connect/plan", plan),
        stub(
            "/api/job",
            job_ended_("Connecting AI apps", "connect", result={"ok": True, "rows": plan["rows"]}),
        ),
        **{"/api/connect/apply": {"job": True}, "cfg": {"reduced": True}},
    )
    clean(out)
    nones = out["v"][:-1]
    # the confirm dialog and the step fade in and the focus ring colour fades (120 ms, tokens.css); nothing moves
    fades = {"opacity", "background-color", "color", "outline-color", "fill", "stroke"}
    fades |= {
        f"border-{side}-color" for side in ("top", "right", "bottom", "left")
    }  # border-color reports its longhands
    assert len(nones) == 6 and all(set(x) <= fades for x in nones), nones
    assert out["v"][-1] == [
        True,
        False,
        None,
    ]  # the fold ran, the guide is closed, no slide left behind


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_slide_and_the_fold_run_and_finish_when_motion_is_allowed(tmp_path, url, base):
    p = wg_variant(base, vault=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            # the phases the slide goes through, in order: a fixed wait reads a stalled frame on a loaded runner (the old screen's wg-out
            # holds its end state until the swap, which a late timer delays past 200 ms), so the steps follow the events instead.
            # The first screen's own wg-fwd (from opening the guide) can start its event late, on a stalled frame, so it is not counted.
            # The out phase is recorded as the app's data-out mark (a microtask after the commit, so it is first); the wg-out animation
            # itself starts at the next frame, and on a stalled frame the 110 ms swap timer wins: the screen swaps and wg-out never starts
            {
                "op": "eval",
                "js": "window.__wg = []; window.__s0 = document.querySelector('.wg-slide'); document.addEventListener('animationstart', (e) => { if (e.animationName.startsWith('wg-') && !(e.target === window.__s0 && e.animationName === 'wg-fwd')) window.__wg.push(e.animationName); }, true); new MutationObserver((ms) => ms.forEach((m) => { if (m.target.hasAttribute('data-out')) window.__wg.push('data-out'); })).observe(document.body, { subtree: true, attributes: true, attributeFilter: ['data-out'] }); 0",
                "skip": True,
            },
            NEXT,
            until_skip("window.__wg.includes('wg-fwd')", 5000),
            ev(
                "window.__wg.join()"
            ),  # first the old screen fades out (data-out, then wg-out when a frame ran) ...
            ev(
                "[document.querySelector('.wg-slide').dataset.dir, getComputedStyle(document.querySelector('.wg-slide')).animationName, window.__wg.includes('wg-fwd')]"
            ),  # ... then the new one slides in
            until_skip(
                "!document.getAnimations().some((a) => (a.animationName || '').startsWith('wg-'))",
                5000,
            ),
            ev(
                "document.getAnimations().map((a) => a.animationName || a.transitionProperty).filter((n) => n.startsWith('wg-'))"
            ),  # the mascot beside the title idles forever (mk-i-*) by design: only the slide must finish
            BACK,
            wait(60),
            ev("document.querySelector('.wg-slide').dataset.dir"),
        ],
    )
    clean(out)
    assert (
        out["v"][0] in ("data-out,wg-out,wg-fwd", "data-out,wg-fwd")
        and out["v"][1][:2] == ["f", "wg-fwd"]
        and out["v"][2] == []
        and out["v"][3] == "b"
    )  # forward slides from the right; none left running after


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_import_claude_opens_setup_with_that_cards_steps_open_and_home_help_is_the_welcome_hash(
    tmp_path, url, base
):
    """Home's claude.ai reminder lands on #import-claude: Setup with the Claude card's steps open. The Help panel of Vault & Settings (web/src/settings/Help.tsx) opens the welcome guide."""
    p = variant(base, vault=1, connect=1, embed=1)
    out = page(
        tmp_path,
        url,
        sp(p),
        [
            wait(500),
            ev(
                "[document.querySelector('#step-history').hasAttribute('data-collapsed'), document.querySelector('#card-claude .k-btn').getAttribute('aria-expanded'), document.querySelector('.gsteps > li.on .gstep-t').textContent, location.hash]"
            ),
        ],
        hash_="#import-claude",
        ready="!!document.querySelector('#step-history')",
    )
    clean(out)
    assert out["v"][0] == [False, "true", "Get your export", "#settings/setup"]
    help_ = (ROOT / "web" / "src" / "settings" / "Help.tsx").read_text(encoding="utf-8")
    assert "openWelcome(1)" in help_


def test_the_new_files_have_no_html_sinks_no_inline_style_and_no_eval():
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|<style|style=\""
    )
    for f in [SRC / "screens" / "setup.tsx", *sorted((SRC / "setup").glob("*"))]:
        assert not sinks.findall(f.read_text(encoding="utf-8")), f


# ---- accessibility: the P2-2 harness on every state ----
GUIDE_OPEN = "(async () => { const w = (ms) => new Promise((r) => setTimeout(r, ms)); %s })()"


A11Y = {
    "setup-nothing-done": (lambda b: variant(b), "#setup", "", None),
    "setup-everything-open": (
        lambda b: variant(b, vault=1, connect=1),
        "#setup",
        GUIDE_OPEN
        % "document.querySelectorAll('.st-step-band .k-btn').forEach((b) => /^(Open|Edit):/.test(b.getAttribute('aria-label')) && b.click()); await w(700); document.querySelector('#card-notes .k-btn').click(); await w(500);",
        None,
    ),
    "setup-guide-step-two-and-the-browser-card": (
        lambda b: variant(b, vault=1, connect=1),
        "#setup",
        GUIDE_OPEN
        % "document.querySelector('.st-step-band .k-btn[aria-label^=\"Open: Add\"]').click(); await w(700); document.querySelector('#card-browser .k-btn').click(); await w(500);",
        None,
    ),
    "setup-local-model-and-failed-search": (
        lambda b: llm_step(b),
        "#setup",
        GUIDE_OPEN
        % "document.querySelectorAll('.st-step-band .k-btn').forEach((b) => /^(Open|Edit):/.test(b.getAttribute('aria-label')) && b.click()); await w(700); document.querySelector('.st-more').click(); await w(500);",
        None,
    ),
    "setup-moved-folder": (
        lambda b: {
            **variant(b),
            "vault": {**b["vault"], "done": False, "moved": True, "path": "D:\\Gone"},
        },
        "#setup",
        "",
        None,
    ),
    "welcome-1": (lambda b: wg_variant(b, vault=1), "#setup", "", FIRST),
    "welcome-2": (
        lambda b: wg_variant(b, vault=1),
        "#setup",
        GUIDE_OPEN % "const n = document.getElementById('wg-next'); n.click(); await w(600);",
        FIRST,
    ),
    "welcome-3": (
        lambda b: wg_variant(b, vault=1),
        "#setup",
        GUIDE_OPEN
        % "for (let i = 0; i < 2; i++) { document.getElementById('wg-next').click(); await w(500); }",
        FIRST,
    ),
    "welcome-4": (
        lambda b: wg_variant(b, vault=1),
        "#setup",
        GUIDE_OPEN
        % "for (let i = 0; i < 3; i++) { document.getElementById('wg-next').click(); await w(500); } await w(500);",
        FIRST,
    ),
    "welcome-1-with-questions-and-a-toast": (
        lambda b: wg_variant(b),
        "#setup",
        GUIDE_OPEN
        % "document.querySelector('.wg-more-t').click(); await w(500); const c = [...document.querySelectorAll('#wg-picks button')]; c[4].click(); c[3].click(); await w(300); document.getElementById('wg-next').click(); await w(900);",
        FIRST,
    ),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(A11Y))
def test_every_setup_and_welcome_state_passes_the_accessibility_harness(tmp_path, url, base, state):
    make, hash_, setup_js, welcome = A11Y[state]
    p = make(base)
    routes = (
        {
            "/api/setup/vault": {
                "status": 400,
                "json": {"error": "That folder is inside Windows' temporary folder. Pick another."},
            }
        }
        if "toast" in state
        else {}
    )
    init = wg_init(p, welcome=welcome or WELCOME_DONE, **routes)
    ready = (
        "!!document.querySelector('#wg-next')"
        if welcome
        else "!!document.querySelector('#step-vault')"
    )
    report = check_a11y(url + hash_, tmp_path, ready_js=ready, init=init, setup=setup_js or None)
    assert report["problems"] == [], report["problems"]


# ---- screenshots (set KEEPFOLD_SHOTS to write them; the default folder is D:/tmp/pt/w3cset-shots) ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url, base):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    cases = {
        "setup-start": (variant(base), "#setup", [], WELCOME_DONE),
        "setup-search-and-connect": (
            variant(base, vault=1),
            "#setup",
            [act("document.querySelector('[aria-label^=\"Open: Search\"]').click(); 0"), wait(700)],
            WELCOME_DONE,
        ),
        "setup-history-guide": (
            variant(base, vault=1, connect=1, embed=1),
            "#setup",
            [
                act(
                    "[...document.querySelectorAll('[aria-label^=\"Open: Add\"]')].forEach((b) => b.click()); 0"
                ),
                wait(700),
                act("document.querySelector('#card-notes .k-btn').click(); 0"),
                wait(500),
            ],
            WELCOME_DONE,
        ),
        "setup-upload": (
            variant(base, vault=1, connect=1, embed=1),
            "#setup",
            [
                act(
                    "[...document.querySelectorAll('[aria-label^=\"Open: Add\"]')].forEach((b) => b.click()); 0"
                ),
                wait(700),
                act("document.querySelector('#card-chatgpt .k-btn').click(); 0"),
                wait(500),
                act("__btn('.gstep-b', 'I have the file').click(); 0"),
                wait(400),
            ],
            WELCOME_DONE,
        ),
        "setup-local-model": (
            llm_step(base),
            "#setup",
            [
                act(OPEN_ALL),
                wait(800),
                act("document.querySelector('.st-more').click(); 0"),
                wait(500),
            ],
            WELCOME_DONE,
        ),
        "setup-done": (
            variant(base, vault=1, connect=1, embed=1, history=1, llm=1),
            "#setup",
            [],
            WELCOME_DONE,
        ),
        "welcome-1": (
            wg_variant(base, vault=1),
            "#setup",
            [
                act("document.querySelector('.wg-more-t').click(); 0"),
                wait(500),
                act(
                    "[...document.querySelectorAll('#wg-picks button')].slice(3, 5).forEach((b) => b.click()); 0"
                ),
                wait(500),
            ],
            FIRST,
        ),
        "welcome-2": (wg_variant(base, vault=1), "#setup", [NEXT, wait(700)], FIRST),
        "welcome-3": (
            wg_variant(base, vault=1),
            "#setup",
            [NEXT, wait(400), NEXT, wait(700)],
            FIRST,
        ),
        "welcome-4": (
            wg_variant(base, vault=1),
            "#setup",
            [NEXT, wait(400), NEXT, wait(400), NEXT, wait(900)],
            FIRST,
        ),
    }
    for name, (p, hash_, steps, welcome) in cases.items():
        for scheme in ("light", "dark"):
            for w, h in ((1440, 900), (375, 760), (320, 700)):
                tall = h if name.startswith("welcome") else 2400 if w == 1440 else 3600
                shots = [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": scheme}],
                    },
                    {"op": "viewport", "w": w, "h": tall},
                    wait(500),
                    *steps,
                    wait(300),
                    {"op": "shot", "path": str(d / f"{name}-{scheme}-{w}.png")},
                ]
                out = page(
                    tmp_path,
                    url,
                    wg_init(p, welcome=welcome),
                    shots,
                    hash_=hash_,
                    ready="!!document.querySelector('#wg-next')"
                    if welcome is FIRST
                    else "!!document.querySelector('#step-vault')",
                )
                clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_it_opens_only_on_an_explicit_welcome_done_false_from_a_200_reply_anything_else_stays_closed_and_silent(
    tmp_path, url, base
):
    """An older app has no /api/app/welcome (404); a stub server may answer an error, nothing usable, or fail: no guide, no banner. Only welcome_done === false opens it."""
    p = wg_variant(base, vault=1)
    cases = [
        ("404", {"status": 404, "json": {"error": "no such route"}}, False),
        ("500", {"status": 500, "json": {"error": "boom"}}, False),
        ("no field", {"vault": True}, False),
        ("not a boolean", {"welcome_done": "no", "vault": True}, False),
        ("null", {"welcome_done": None, "vault": True}, False),
        ("network failure", "fail", False),
        ("explicit false", {"welcome_done": False, "vault": True}, True),
    ]
    for name, welcome, opens in cases:
        out = page(
            tmp_path,
            url,
            wg_init(p, welcome=welcome),
            [
                wait(1800),
                ev(
                    "[!!document.querySelector('#welcome'), document.body.textContent.includes('has stopped')]"
                ),
            ],
            hash_="#setup",
            ready="!!document.querySelector('#step-vault')",
        )
        clean(out)
        assert out["v"][0][0] is opens, name  # the guide only when the app asks for it
        assert name == "network failure" or out["v"][0][1] is False, (
            name
        )  # no app-has-stopped banner from the guide (a dead network shows the shell's own, from the sidebar's Needs you count)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_an_empty_setup_answer_throws_nothing_setup_and_the_guide_still_draw_a_readable_board(
    tmp_path, url, base
):
    """An older app or a stub answers /api/setup with {}: the answer is given its empty shape where it enters, so neither Setup nor the guide (all four screens) throws."""
    out = wg_page(
        tmp_path,
        url,
        {},
        [
            ev(
                "[!!document.querySelector('#welcome'), document.querySelector('#wg-title') && document.querySelector('#wg-title').textContent]"
            ),
            wait(700),
            click("#wg-x"),
            uw("!document.querySelector('#welcome')"),
            wait(500),
            ev(
                "[document.querySelector('#s-setup .setup-top .st-steptext').textContent, [...document.querySelectorAll('.st-step h2')].map((h) => h.textContent)]"
            ),
        ],
    )
    clean(out)  # no page error, no CSP report
    v = out["v"]
    assert v[0] == [True, "What will you use Keepfold for?"]
    assert v[1][0] == "0 of 5 done"
    assert v[1][1] == [
        "Notes folder",
        "Connect AI apps",
        "Search model",
        "Add your history",
        "Local model",
        "Try it",
    ]
    # a partial answer (only the notes folder known): all four guide screens draw
    part = wg_page(
        tmp_path,
        url,
        {"vault": {"done": True}},
        [
            NEXT,
            wait(500),
            NEXT,
            wait(500),
            NEXT,
            wait(700),
            ev(
                "[document.querySelector('#wg-title').textContent, !!document.querySelector('#wg-body')]"
            ),
        ],
    )
    clean(part)
    assert part["v"][0] == ["Try it: three prompts", True]
