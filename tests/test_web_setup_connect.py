# ruff: noqa: E501, F811
"""Setup in the real browser: the connect step, the local model step and every control.
Part 3 of 5; the shared setup is in _web_setup_helpers.py."""

import pytest
from _web_egress_helpers import llm_payload
from _web_egress_helpers import page as egress_page
from _web_egress_helpers import setup as egress_setup
from _web_setup_helpers import (  # noqa: F401  (fixtures)
    NEXT,
    OPEN_ALL,
    RO,
    act,
    base,
    clean,
    llm_step,
    page,
    sp,
    uw,
    variant,
    wg_page,
    wg_variant,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    TOASTS,
    click,
    ev,
    live,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import fnstub, stub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_connect_step_found_apps_reason_when_blocked_claude_desktop_steps_and_the_way_to_connect(
    tmp_path, url, base
):
    """Connect AI apps + test_app_js.py :2427: Connect <names> waits for the notes folder with its reason tied to it; No other AI app found offers Get Claude Desktop;
    Claude Desktop's two steps and the tip once it is connected."""
    p = variant(base)
    p["order"] = [
        "connect",
        "vault",
        "embed",
        "history",
        "llm",
    ]  # the first undone step is Connect, though the notes folder is not done
    out = page(
        tmp_path,
        url,
        sp(p),
        [ev(RO("#step-connect")), ev("document.querySelector('#connect-need').textContent")],
    )
    clean(out)
    r = out["v"][0][0]
    assert (
        r["label"] == "Found: X"
        and r["btns"] == [["Connect X", None, True, "connect-need", None]]
        and out["v"][1] == "Set up the notes folder first."
    )
    assert r["detail"].startswith(
        "This is what lets Claude and your other AI apps know you. Keepfold adds itself to each app’s settings; you see the exact files first, and each one is backed up."
    )
    q = variant(base, vault=1)
    q["connect"] = []
    out = page(
        tmp_path,
        url,
        sp(q),
        [
            ev(RO("#step-connect")),
            ev(
                "[...document.querySelectorAll('#step-connect a')].map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('aria-label')])"
            ),
        ],
    )
    assert out["v"][0][0]["label"] == "No other AI app found" and out["v"][1][0] == [
        "Get Claude Desktop",
        "https://claude.ai/download",
        "Get Claude Desktop, opens a website",
    ]
    c = variant(base, vault=1)
    c["connect"] = [
        {"id": "claude-desktop", "label": "Claude Desktop", "detected": True, "connected": True}
    ]
    out = page(
        tmp_path,
        url,
        sp(c),
        [
            act(OPEN_ALL),
            wait(700),
            ev(
                "[document.querySelector('#step-connect .csteps ol').tagName, [...document.querySelectorAll('#step-connect .csteps li')].map((l) => l.firstElementChild.textContent), [...document.querySelectorAll('#step-connect .csteps li .block')].map((b) => b.textContent), [...document.querySelectorAll('#step-connect .csteps .k-btn')].map((b) => [b.textContent, b.getAttribute('href'), b.getAttribute('aria-label')]), document.querySelector('#step-connect .csteps .help').textContent]"
            ),
            act("document.querySelector('#step-connect .csteps li .k-btn').click(); 0"),
            wait(300),
            ev("window.__copied"),
        ],
    )
    clean(out)
    claude = c["claude"]
    ol, titles, blocks, btns, tip = out["v"][0]
    assert ol == "OL" and titles == ["Claude Desktop instructions", "Claude Desktop skill"]
    assert (
        blocks[0] == claude["paste"]
        and "First turn on Code execution and file creation on that page, then upload" in blocks[1]
    )
    assert btns == [
        ["Copy instructions", None, None],
        [
            "Download keepfold-skill.zip",
            claude["skill_url"],
            "Download keepfold-skill.zip, opens a website",
        ],
    ]
    assert (
        tip
        == "When Claude asks before a Keepfold tool call, choose Always allow, or saving stops at every prompt."
        and out["v"][1] == [claude["instructions"]]
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_choose_apps_one_by_one_goes_to_connect_and_try_it_offers_copy_rows_chat_and_the_other_section(
    tmp_path, url, base
):
    p = variant(base, vault=1, connect=1, embed=1, history=1, llm=1)
    out = page(
        tmp_path,
        url,
        sp(p),
        [
            ev(
                "[document.querySelector('#step-finish').hasAttribute('data-collapsed'), document.querySelector('#step-finish .pad p').textContent, [...document.querySelectorAll('#step-finish .prompts li')].map((l) => [l.querySelector('pre').textContent, l.querySelector('.k-btn').textContent]), document.querySelector('#step-finish .help').textContent]"
            ),
            ev(RO("#step-finish")),
            act("document.querySelector('#step-finish .prompts li .k-btn').click(); 0"),
            wait(300),
            ev("window.__copied"),
            click("#step-finish a[href='#chat']"),
            uw("document.querySelector('main h1').textContent === 'Chat'"),
            ev(
                "[location.hash, document.activeElement.tagName, document.querySelector('main h1').textContent]"
            ),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][0] is False
        and v[0][1] == "Restart X first, so it loads Keepfold. Then try these in Claude:"
    )
    assert [x[0] for x in v[0][2]] == [
        "what do you know about me?",
        "/keepfold",
        "remember that I prefer short answers",
    ] and all(x[1] == "Copy" for x in v[0][2])
    assert (
        v[0][3]
        == "This step never gets a check mark: Keepfold cannot see your chats in Claude. When Claude answers one of these using Keepfold, you are set."
    )
    assert [(r["label"], [b[0] for b in r["btns"]], [b[4] for b in r["btns"]]) for r in v[1]] == [
        ("Chat", ["Open Chat"], ["#chat"]),
        ("Browsing", ["Open"], ["#" + "brow" + "se"]),
    ]
    assert v[2] == [v[0][2][0][0]] and v[3][0] == "#chat" and v[3][2] == "Chat"
    q = variant(base, vault=1, connect=0)
    q["connect"] = []
    out = page(
        tmp_path,
        url,
        sp(q),
        [act(OPEN_ALL), wait(700), ev("document.querySelector('#step-finish .pad p').textContent")],
    )
    assert (
        out["v"][0] == "Connect an AI app first (above) and restart it. Then try these in Claude:"
    )
    c = variant(base, vault=1, connect=1)
    c["connect"] = [
        {"id": "claude-desktop", "label": "Claude Desktop", "detected": True, "connected": True}
    ]
    out = page(
        tmp_path,
        url,
        sp(c),
        [act(OPEN_ALL), wait(700), ev("document.querySelector('#step-finish .pad p').textContent")],
    )
    assert out["v"][0].startswith(
        "Restart Claude Desktop first, so it loads Keepfold. Claude Desktop loads Keepfold only when it starts"
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_local_model_step_runners_sizes_runner_choice_and_set_up(tmp_path, url, base):
    p = llm_step(base)
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/setup/install": {"job": True}, "/api/setup/model": {"job": True}}),
        [
            act(OPEN_ALL),
            wait(300),
            until_skip(
                "document.getAnimations().every((a) => a.playState !== 'running' || !isFinite(a.effect.getComputedTiming().endTime))"
            ),
            ev(RO("#step-llm")),
            ev(
                "[...document.querySelectorAll('#step-llm .st-code pre')].map((x) => x.textContent)"
            ),
            ev(
                "[...document.querySelectorAll('#step-llm [role=radio]')].map((r) => [r.dataset.id, r.getAttribute('aria-checked')])"
            ),
            ev(
                "[document.querySelector('#step-llm .k-btn[data-variant=primary]').textContent, document.querySelector('#step-llm .k-btn[data-variant=primary]').disabled, document.querySelector('#step-llm .k-btn[data-variant=primary]').getAttribute('aria-describedby'), document.querySelector('#m-help').textContent]"
            ),
            click("#step-llm .st-more"),
            until_skip("document.querySelectorAll('#m-more [role=radio]').length === 2"),
            ev("[...document.querySelectorAll('#m-more [role=radio]')].map((r) => r.textContent)"),
            click("[data-id='9b']"),
            until_skip(
                "document.querySelector(\"[data-id='9b']\").getAttribute('aria-checked') === 'true'"
            ),
            ev(
                "[document.querySelector('#step-llm .k-btn[data-variant=primary]').textContent, document.querySelector(\"[data-id='9b']\").getAttribute('aria-checked')]"
            ),
            click("#step-llm .st-more"),
            until_skip("!document.querySelector('#m-more')"),
            ev(
                "[document.querySelector(\"[data-id='2b']\").getAttribute('aria-checked'), !!document.querySelector('#m-more')]"
            ),  # closing it puts the 2B back
            click("#step-llm .kr-row .k-btn"),
            until_skip("window.__posts.length > 0"),
            ev("window.__posts"),
        ],
    )
    clean(out)
    v = out["v"]
    oll = v[0][0]
    assert (
        oll["label"] == "OllamaRecommended"
        and oll["value"] == "not installed"
        and oll["btns"][0][0]
        == "Install Ollama (about 1 GB, via winget package Ollama.Ollama, from ollama.com)"
    )
    assert (
        [r["label"] for r in v[0]] == ["OllamaRecommended", "LM Studio", "This computer"]
        and v[0][1]["btns"][0][0] == "I’ll use LM Studio"
        and v[0][1]["value"] == "not installed"
    )
    assert v[1] == ["winget install --id Ollama.Ollama"]
    assert [x[0] for x in v[2]][:1] == ["2b"] and v[2][0][1] == "true"
    assert (
        v[3][0] == "Set up Qwen 3.5 2B (about 2 GB, from ollama.com)"
        and v[3][1] is True
        and v[3][2] == "m-help"
        and v[3][3] == "Install or start a runner first (above)."
    )
    assert (
        len(v[4]) == 2
        and "Qwen 3.5 4B" in v[4][0]
        and "Larger: slower to download" in v[4][0]
        and "Better one-line summaries." in v[4][0]
    )
    assert v[5] == ["Set up Qwen 3.5 9B (about 6 GB, from ollama.com)", "true"] and v[6] == [
        "true",
        False,
    ]
    assert v[7] == [["/api/setup/install", {}]]
    # a runner found: Set up is on, and posts the model and the runner
    q = llm_step(
        base, runner={"done": True, "ollama": {"found": True, "serving": True, "state": "running"}}
    )
    out = page(
        tmp_path,
        url,
        sp(q, **{"/api/setup/model": {"job": True}}),
        [
            act(OPEN_ALL),
            wait(300),
            until_skip(
                "document.getAnimations().every((a) => a.playState !== 'running' || !isFinite(a.effect.getComputedTiming().endTime))"
            ),
            ev(
                "[document.querySelector('#step-llm .k-btn[data-variant=primary]').disabled, document.querySelector('#m-help').textContent, document.querySelector('[data-id=lmstudio]').hasAttribute('data-disabled'), document.querySelector('[data-id=ollama]').getAttribute('aria-checked')]"
            ),
            click("#step-llm .k-btn[data-variant=primary]"),
            until_skip("window.__posts.length > 0"),
            ev("window.__posts"),
        ],
    )
    clean(out)
    assert out["v"][0] == [
        False,
        "Downloads it here with progress (Cancel stops it), then sends one made-up sentence and turns the local model on when it answers.",
        True,
        "true",
    ]
    assert out["v"][1] == [["/api/setup/model", {"model": "2b", "runner": "ollama"}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_local_model_step_installed_models_use_this_one_and_test_and_model_names_are_text(
    tmp_path, url, base
):
    evil = "<img src=x onerror=alert(1)>"
    inst = [
        {
            "name": "Qwen 3.5 2B",
            "params": "2B",
            "size": 2 * 10**9,
            "runner": "lmstudio",
            "model": "qwen/qwen3.5-2b",
        },
        {"name": evil, "params": "", "size": None, "runner": "ollama", "model": evil},
    ]
    p = llm_step(
        base,
        model={"installed": inst},
        test={"done": False, "model": "qwen/qwen3.5-2b", "runner": "lmstudio"},
    )
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/llm/settings": {}, "/api/llm/test": {"job": True}}),
        [
            # the click goes to the button's centre: wait for the steps' opening animations to end first (a fixed 700 ms missed under load)
            act(OPEN_ALL),
            wait(300),
            until_skip(
                "document.getAnimations().every((a) => a.playState !== 'running' || !isFinite(a.effect.getComputedTiming().endTime))"
            ),
            ev(RO("#step-llm") + ".slice(0, 2)"),
            ev("document.querySelectorAll('#step-llm img').length"),
            click(f"#step-llm [aria-label='Use this one: {evil}']"),
            until_skip("window.__posts.length > 0 && " + TOASTS + ".length > 0", 4000),
            ev("[window.__posts, " + TOASTS + "]"),
            click("#step-llm [aria-label^='Test: Qwen']"),
            until_skip("window.__posts.length > 1", 4000),
            ev("window.__posts.slice(-1)"),
            ev("document.querySelector('#step-llm .pad.soft').textContent"),
        ],
    )
    clean(out)
    v = out["v"]
    assert [(r["label"], r["value"], [b[1] for b in r["btns"]]) for r in v[0]] == [
        ("Qwen 3.5 2B, 2B, 2.0 GB", "LM Studio, in use", ["Test: Qwen 3.5 2B, 2B, 2.0 GB"]),
        (evil, "Ollama", [f"Use this one: {evil}"]),
    ]
    assert (
        v[1] == 0
        and v[2][0] == [["/api/llm/settings", {"model": evil, "runner": "ollama", "enabled": True}]]
        and v[2][1] == [f"Using {evil}. Test it next."]
    )
    assert (
        v[3] == [["/api/llm/test", {}]]
        and v[4]
        == "You already have 2 models Keepfold can use. Use one, and nothing more downloads."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_every_control_sends_once_shows_busy_and_a_failure_is_an_error_toast(
    tmp_path, url, base
):
    """test_app_js.py :1826 for Setup: a double click sends once (busy, never disabled), the right body each time, an error answer is a toast."""
    p = variant(base)
    p["connect"] = []
    p["git"] = {
        "found": False,
        "enabled": True,
        "install": {
            "run": ["winget"],
            "source": "winget",
            "size": "about 60 MB",
            "page": "https://git-scm.com",
            "license": "https://git-scm.com/l",
        },
    }
    slow = "(o) => new Promise((r) => setTimeout(() => r({job: true}), 2500))"
    out = page(
        tmp_path,
        url,
        sp(p, fnstub("/api/setup/vault", slow), **{"/api/setup/git": {"job": True}}),
        [
            click("#step-vault .k-btn[data-variant=primary]"),
            wait(60),
            click("#step-vault .k-btn[data-variant=primary]"),
            ev(
                "document.querySelector('#step-vault .k-btn[data-variant=primary]').getAttribute('aria-busy')"
            ),
            wait(3000),
            ev(
                "[window.__posts, document.querySelector('#step-vault .k-btn[data-variant=primary]').getAttribute('aria-busy'), document.querySelector('#step-vault .k-btn[data-variant=primary]').disabled]"
            ),
            click("#step-vault .kr-row .k-btn"),
            wait(300),
            ev("window.__posts.slice(-1)"),
        ],
    )
    clean(out)
    assert (
        out["v"][0] == "true"
        and out["v"][1][0] == [["/api/setup/vault", {"path": p["vault"]["path"]}]]
        and out["v"][1][1:] == [None, False]
    )
    assert out["v"][2] == [["/api/setup/git", {}]]
    boom = {"status": 400, "json": {"error": "boom /api/setup"}}
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/setup/vault": boom}),
        [
            click("#step-vault .k-btn[data-variant=primary]"),
            wait(500),
            ev(TOASTS),
            ev("!!document.querySelector('.toast-torn')"),
        ],
    )
    clean(out)
    assert out["v"] == [["boom /api/setup"], False]  # no torn stripe now


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_stepped_job_reads_its_step_and_the_search_model_job_makes_setup_read_its_state_again(
    tmp_path, url, base
):
    """test_app_js.py :1375 (the job line's words) and searchTick: while 'Downloading the search model' runs, /api/setup is read again every 4 s or more."""
    p = variant(base, vault=1, connect=1)
    job = {
        "name": "Downloading the search model",
        "section": "setup",
        "running": True,
        "cancellable": True,
        "line": "",
        "seconds": 9,
        "error": None,
        "result": None,
        "progress": {
            "step": 3,
            "steps": 5,
            "label": "checking titles",
            "done": 42,
            "total": 100,
            "pct": 42,
            "overall": 48,
            "eta_s": 130,
        },
    }
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/job": {"job": job}}),
        [
            uw("document.querySelector('#jobline').dataset.state === 'running'"),
            ev(
                "[document.querySelector('#job-line').textContent, document.querySelector('#jobline').hasAttribute('data-determinate'), document.querySelector('#jobline').style.getPropertyValue('--f')]"
            ),
            ev("window.__urls.filter((u) => u === 'GET /api/setup').length"),
            wait(9500),
            ev("window.__urls.filter((u) => u === 'GET /api/setup').length"),
        ],
    )
    clean(out)
    assert out["v"][0] == ["Step 3 of 5, checking titles, 42%, about 2 min left", True, "0.48"]
    assert out["v"][2] - out["v"][1] in (2, 3)  # about every 4 s, not every 600 ms poll


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_job_button_waits_for_the_running_job_setup_setup_job_buttons_are_disabled_and_say_what_they_wait_for(
    tmp_path, url, base
):
    """ROW20B (TRIAGE-UI row 20, U89): while 'Downloading the search model' runs, a Setup button that starts a job is aria-disabled (still focusable) and reads 'Waiting for <job>'; it is enabled again once the job ends."""
    p = variant(base, vault=1, embed=1)
    job = {
        "name": "Downloading the search model",
        "section": "setup",
        "running": True,
        "cancellable": True,
        "line": "",
        "seconds": 9,
        "error": None,
        "result": None,
        "progress": None,
    }
    waiting = "[...document.querySelectorAll('#s-setup button')].filter((b) => b.textContent.includes('Waiting for Downloading the search model'))"
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/job": {"job": job}}),
        [
            act(OPEN_ALL),
            uw(f"{waiting}.length > 0"),
            ev(
                f"{waiting}.map((b) => [b.disabled || b.getAttribute('aria-disabled') === 'true', b.getAttribute('aria-label')])"
            ),
            # ROW20C: a waiting button stays focusable (aria-disabled, not disabled), so keyboard focus is not dropped
            ev(
                "(() => { const b = "
                + waiting
                + "[0]; b.focus(); return document.activeElement === b; })()"
            ),
        ],
    )
    clean(out)
    assert out["v"][0] and all(disabled and label is None for disabled, label in out["v"][0])
    assert out["v"][1] is True


JOB_WAIT = {
    "name": "Setting up the vault",
    "section": "setup",
    "running": True,
    "cancellable": True,
    "line": "",
    "seconds": 9,
    "error": None,
    "result": None,
    "progress": None,
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_welcome_next_waits_for_a_running_job_it_would_start_and_a_click_starts_nothing(
    tmp_path, url, base
):
    """BTNLAST: on the welcome guide's screen 1 the notes folder is not set up yet, so Next starts a vault job. While another job runs,
    Next is aria-disabled (still focusable), reads 'Waiting for <job>', and a click starts nothing."""
    p = wg_variant(base)  # the vault is not done: Next would start the vault job
    waiting = "(() => { const b = document.getElementById('wg-next'); return !!b && b.textContent.includes('Waiting for Setting up the vault'); })()"
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            uw(waiting),
            ev(
                "(() => { const b = document.getElementById('wg-next'); b.focus(); return [b.getAttribute('aria-disabled'), b.disabled, document.activeElement === b, b.textContent.trim()]; })()"
            ),
            ev("window.__posts.length"),
            NEXT,
            wait(300),
            ev("[window.__posts.length, document.getElementById('wg-next').textContent.trim()]"),
        ],
        **{"/api/job": {"job": JOB_WAIT}},
    )
    clean(out)
    assert out["v"][0] == ["true", False, True, "Waiting for Setting up the vault"]
    assert out["v"][2] == [out["v"][1], "Waiting for Setting up the vault"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_local_model_download_waits_for_another_running_job_and_a_click_starts_nothing(
    tmp_path, url
):
    """BTNLAST: the Download button of Local model starts a pull. While another job runs it is aria-disabled (still focusable),
    reads 'Waiting for <job>', and a click neither posts nor asks for a name."""
    job = dict(JOB_WAIT, name="Downloading the search model")
    waiting = "!!document.querySelector('#llm-pull-row .k-pbtn') && document.querySelector('#llm-pull-row .k-pbtn').textContent.includes('Waiting for Downloading the search model')"
    init = egress_setup(
        None,
        stub("/api/llm", llm_payload()),
        stub("/api/llm/settings", {}),
        stub("/api/job", {"job": job}),
    )
    out = egress_page(
        tmp_path,
        url,
        init,
        [
            uw(waiting),
            ev(
                "(() => { const b = document.querySelector('#llm-pull-row .k-pbtn'); b.focus(); return [b.getAttribute('aria-disabled'), b.disabled, document.activeElement === b, b.textContent.trim()]; })()"
            ),
            ev("[window.__posts.length, " + TOASTS + "]"),
            click("#llm-pull-row .k-pbtn"),
            wait(300),
            ev("[window.__posts.length, " + TOASTS + "]"),
        ],
        hash_="#llm",
        ready="!!document.querySelector('#llm-pull-row')",
    )
    clean(out)
    assert out["v"][0] == ["true", False, True, "Waiting for Downloading the search model"]
    assert out["v"][1] == out["v"][2]
