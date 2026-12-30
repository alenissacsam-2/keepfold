# ruff: noqa: E501, F811
"""The local-model (LLM) screen in the real browser: boards, controls, download, a11y and shots.
Part 2 of 2; the shared setup is in _web_egress_helpers.py."""

import os

import pytest
from _web_egress_helpers import (
    ESC,
    LAB,
    OPEN,
    SHOTS,
    SRC,
    axe_both,
    clean,
    eg_payload,
    llm_payload,
    page,
    registry,
    setup,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    TOASTS,
    click,
    ev,
    key,
    live,
    until,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import fnstub, stub
from a11y_harness import AXE, check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


def llm_page(tmp_path, url, p, steps, *more, reduced=False, **routes) -> dict:
    init = setup(
        None,
        stub("/api/llm", p),
        stub("/api/llm/settings", {}),
        stub("/api/llm/load", {"job": True}),
        stub("/api/llm/test", {"job": True}),
        *more,
        **routes,
    )
    return page(
        tmp_path,
        url,
        init,
        steps,
        hash_="#llm",
        ready="!!document.querySelector('#llm-runner, #s-llm .st-panel')",
        reduced=reduced,
    )


BOARDS = "[...document.querySelectorAll('#s-llm .st-panel')].map((b) => [b.querySelector('h2').textContent, (b.querySelector('.st-note') || {}).textContent || null, b.querySelectorAll('.kr-row').length])"


SROWS = """[...document.querySelectorAll('%s .kr-row')].map((r) => ({ label: (r.querySelector('.kr-label') || {}).textContent, state: (r.querySelector('.k-state') || {}).textContent || null,
  value: (r.querySelector('.kr-val') || {}).textContent || null, detail: (r.querySelector('.kr-detail') || {}).textContent || null,
  buttons: [...r.querySelectorAll('.kr-acts button, .kr-acts a')].map((b) => [b.getAttribute('aria-label') || b.textContent, b.dataset.variant, b.disabled || null]) }))"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_not_available_is_one_board_with_todays_sentence_and_nothing_else(tmp_path, url):
    out = llm_page(
        tmp_path,
        url,
        {"available": False},
        [ev(BOARDS), ev("document.querySelector('#s-llm .body').textContent")],
    )
    clean(out)
    assert (
        out["v"][0] == [["Local model", None, 0]]
        and out["v"][1] == "Local modelNot available in this version yet."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_model_name_is_a_card_title_size_on_a_phone_and_one_sentence_helps_the_buttons(
    tmp_path, url
):
    """U2-17: a long model name takes 15 px on a phone (not 20 px over four lines) and may break anywhere; the helper under Installed models is
    one sentence."""
    out = llm_page(
        tmp_path,
        url,
        llm_payload(model="qwen3.5:4b", enabled=True),
        [
            {"op": "viewport", "w": 375, "h": 812, "skip": True},
            wait(300),
            ev(
                "(() => { const n = getComputedStyle(document.querySelector('#llm-model .lm-name')); return [n.fontSize, n.overflowWrap]; })()"
            ),
            ev("document.querySelector('#llm-model-board .kr-detail').textContent"),
        ],
    )
    clean(out)
    assert out["v"][0] == ["15px", "anywhere"]
    assert out["v"][1].startswith(
        "Pick a model above; it is saved at once. Load starts an LM Studio model and Test checks that it answers. Get models"
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_shows_the_runner_the_model_and_the_download_boards_with_todays_words(tmp_path, url):
    p = llm_payload(
        model="qwen3.5:4b",
        loaded=["qwen/qwen3.5-2b"],
        server_port=1234,
        lms="C:\\Users\\x\\.lmstudio\\bin\\lms.exe",
        enabled=True,
    )
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev(BOARDS),
            ev(SROWS % "#llm-runner"),
            ev("document.querySelector('#llm-model .lm-on .lm-name').textContent"),
            ev(SROWS % "#llm-model-board"),
        ],
    )
    clean(out)
    boards, runner, trigger, model = out["v"]
    assert [b[0] for b in boards] == [
        "Model settings",
        "Runner",
        "Download an Ollama model",
    ] and boards[0][1] == "chosen: qwen3.5:4b"
    assert [(r["label"], r["state"], r["value"]) for r in runner] == [
        ("Ollama", "Ready", "2 models"),
        ("LM Studio", "Ready", "found"),
        ("LM Studio server", "Ready", "on, port 1234"),
        ("Loaded now", "Ready", "qwen/qwen3.5-2b"),
    ]
    assert (
        runner[1]["detail"] == "C:\\Users\\x\\.lmstudio\\bin\\lms.exe"
        and runner[1]["buttons"] == []
    )
    assert trigger == "qwen3.5:4b"
    assert [r["label"] for r in model if r["label"]][-2:] == [
        "Use the local model",
        "Model for background work (optional)",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_runner_off_states_and_the_get_lm_studio_link_that_says_it_opens_a_website(
    tmp_path, url
):
    p = llm_payload(ollama=None, ollama_state="not_installed", lms=None, loaded=[], model=None)
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev(SROWS % "#llm-runner"),
            ev(
                "(() => { const a = document.querySelector('#llm-runner a'); return [a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('rel'), a.getAttribute('aria-label'), a.textContent, a.dataset.variant]; })()"
            ),
        ],
    )
    clean(out)
    rows, link = out["v"]
    assert [(r["label"], r["state"], r["value"]) for r in rows] == [
        ("Ollama", "Off", "not installed"),
        ("LM Studio", "Off", "not found"),
        ("LM Studio server", "Off", "off"),
        ("Loaded now", "Off", "nothing"),
    ]
    assert link == [
        "https://lmstudio.ai/download",
        "_blank",
        "noopener noreferrer",
        "Get LM Studio, opens a website",
        "Get LM Studio",
        "ghost",
    ]  # quiet, with the icon; the name says where it goes
    for state, word in (("stopped", "installed, not running"), ("running", "running")):
        out = llm_page(
            tmp_path, url, llm_payload(ollama=None, ollama_state=state), [ev(SROWS % "#llm-runner")]
        )
        assert out["v"][0][0]["value"] == word


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_models_are_radio_cards_grouped_by_runner_and_nothing_chosen_disables_the_buttons_with_a_reason(
    tmp_path, url
):
    p = llm_payload(model=None, background_model=None)
    btns = "[...document.querySelectorAll('#llm-model-board .kr-row:has(#llm-need) .kr-acts .k-btn')].map((b) => [b.textContent, b.disabled, b.getAttribute('aria-describedby')])"
    chosen = "[...document.querySelectorAll('#llm-model .lm-on .lm-acts .k-btn')].map((b) => [b.textContent, b.disabled, b.getAttribute('aria-describedby')])"
    need = "[(document.querySelector('#llm-need') || {}).textContent, (document.querySelector('#llm-need') || {}).id]"
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev(btns),
            ev(need),
            ev("document.querySelector('#llm-model').getAttribute('aria-label')"),
            ev("document.querySelectorAll('#llm-model .lm-on').length"),
            ev(
                "[...document.querySelectorAll('#llm-model [role=radio]')].map((r) => [r.querySelector('.lm-name').textContent, r.closest('.lm-card').dataset.runner, r.getAttribute('aria-checked')])"
            ),
            click("#llm-model [data-opt='1']"),
            wait(300),
            ev(btns),
            ev(chosen),
            ev(need),
            ev("document.querySelector('#llm-model .lm-on .lm-name').textContent"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        ["Load", True, "llm-need"],
        ["Test", True, "llm-need"],
    ]  # disabled as today, the reason tied to each
    assert v[1] == ["Choose a model first.", "llm-need"] and v[2] == "Model" and v[3] == 0
    assert v[4] == [
        ["qwen3.5:4b", "ollama", "false"],
        ["qwen3.5:2b", "ollama", "false"],
        ["qwen/qwen3.5-2b", "lmstudio", "false"],
    ]  # one card per installed model, the runner on each
    assert (
        v[5] == []
        and v[6] == [["Load", True, None], ["Test", False, None]]
        and v[7] == [None, None]
        and v[8] == "qwen3.5:2b"
    )  # Ollama model: Load stays off; the buttons moved onto the chosen card


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_every_control_sends_once_shows_busy_and_says_what_happened(tmp_path, url):
    """test_app_js.py :1826's llm part: a double click sends once, a failure is an error toast, the right body and toast each time."""
    p = llm_payload(model="qwen/qwen3.5-2b", runner="lmstudio", enabled=False)
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev("window.__stub['/api/job'] = {job: null}; 0"),
            click(
                "#llm-model .lm-card:nth-child(1) [role=radio]"
            ),  # picking a model applies it at once
            wait(60),
            click(
                "#llm-model .lm-card:nth-child(1) [role=radio]"
            ),  # the picked one again: nothing new is sent
            # the pick saves ~500 ms after the last change: wait for the post, not for 800 ms (a late timer on a loaded runner)
            until_skip("window.__posts.length >= 1"),
            ev("window.__posts.length"),
            ev(
                "window.__hold = false; window.__resolve(); 0"
            ),  # the answer is held until both clicks are in
            until_skip(TOASTS + ".includes('Saved.')"),
            ev(
                "[window.__posts, document.querySelector('#llm-model .lm-card:nth-child(1) [role=radio]').getAttribute('aria-checked'), "
                + TOASTS
                + "]"
            ),
            ev("window.__posts.length = 0; 0"),
            click(
                "#llm-model .lm-card:nth-child(3) [role=radio]"
            ),  # the LM Studio model: Load and Test come on
            # its save posts ~500 ms after the pick and says Saved.: Load must follow it, so wait for both, not for 600 ms
            until_skip(
                "window.__posts.some((p) => p[0] === '/api/llm/settings') && "
                + TOASTS
                + ".includes('Saved.')"
            ),
            ev(
                "[...document.querySelectorAll('#llm-model .lm-on .lm-acts button')].find((b) => b.textContent === 'Load').click(); 0"
            ),
            wait(400),
            ev(
                "[...document.querySelectorAll('#llm-model .lm-on .lm-acts button')].find((b) => b.textContent === 'Test').click(); 0"
            ),
            wait(400),
            # the two picks' Undo toasts hold both slots (an info toast is then only said aloud): close them first
            {
                "op": "eval",
                "js": "document.querySelectorAll('.toast-x').forEach((b) => b.click()); 0",
                "skip": True,
            },
            wait(500),
            click("#llm-on [role=switch]"),
            until("window.__posts.length >= 3"),
            wait(800),
            ev("[window.__posts, " + TOASTS + "]"),
            ev("window.__posts.length = 0; 0"),
            click("#llm-bg"),  # the background model applies the moment it is picked
            until_skip("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            click(".k-pop-item[data-opt='qwen3.5:4b']"),
            wait(400),
            ev("[window.__posts, " + TOASTS + "]"),
        ],
        "window.__hold = true; 0",
        fnstub(
            "/api/llm/settings",
            "(o) => (window.__hold ? new Promise((r) => { window.__resolve = () => r({}); }) : {})",
        ),
    )
    clean(out)
    v = out["v"]
    assert v[1] == 1  # the double click sent once, while the answer was held
    assert v[3] == [
        [["/api/llm/settings", {"model": "qwen3.5:4b", "runner": "ollama"}]],
        "true",
        ["Saved."],
    ]  # a picked model applies at once: one post, the radio checked, Saved
    assert v[8][0] == [
        [
            "/api/llm/settings",
            {"model": "qwen/qwen3.5-2b", "runner": "lmstudio"},
        ],  # the LM Studio pick applies at once
        ["/api/llm/load", {"model": "qwen/qwen3.5-2b"}],
        ["/api/llm/test", {}],
        ["/api/llm/settings", {"enabled": True}],
    ]
    assert "Local model on." in v[8][1]
    assert (
        v[10][0] == [["/api/llm/settings", {"background_model": "qwen3.5:4b"}]]
        and v[10][1][-1] == "Saved."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_a_failing_answer_is_an_error_toast_for_every_control(tmp_path, url):
    boom = {"status": 400, "json": {"error": "boom /api/llm"}}
    out = llm_page(
        tmp_path,
        url,
        llm_payload(model="qwen3.5:4b"),
        [
            click(
                "#llm-model .lm-card:nth-child(2) [role=radio]"
            ),  # a refused pick goes back to the chosen model
            # the pick saves ~500 ms after the last change: wait for the refusal's toast, not for 900 ms
            until_skip(TOASTS + ".includes('boom /api/llm')"),
            ev(TOASTS),
            ev("!!document.querySelector('.toast-ic')"),
            click("#llm-on [role=switch]"),
            until_skip(
                TOASTS
                + ".length >= 2 && document.querySelector('#llm-on [role=switch]').getAttribute('aria-checked') === 'false'"
            ),
            ev(
                "["
                + TOASTS
                + ", document.querySelector('#llm-on [role=switch]').getAttribute('aria-checked'), !!document.querySelector('#llm-on .saved')]"
            ),
        ],
        stub("/api/llm/settings", boom),
    )
    clean(out)
    assert out["v"][0] == ["boom /api/llm"] and out["v"][1] is True
    assert (
        out["v"][2]
        == [
            ["boom /api/llm", "boom /api/llm"],
            "false",
            False,
        ]
    )  # an error toast keeps its slot, so the second one joins it; the box goes back and no Saved mark shows


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_background_model_that_is_gone_shows_not_found_now_in_ink_soft(tmp_path, url):
    out = llm_page(
        tmp_path,
        url,
        llm_payload(background_model="gone-model:1b"),
        [
            ev("document.querySelector('#llm-bg').textContent"),
            click("#llm-bg"),
            until("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            wait(250),
            ev("[...document.querySelectorAll('.k-pop [role=option]')].map((o) => o.textContent)"),
        ],
    )
    clean(out)
    assert (
        out["v"][0] == "gone-model:1b (not found now)"
        and out["v"][2][-1] == "gone-model:1b (not found now)"
        and out["v"][2][0] == "Same as the model above"
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_error_note_is_a_row_with_the_torn_edge_and_model_names_are_text_only(tmp_path, url):
    evil = "<img src=x onerror=alert(1)>"
    p = llm_payload(
        error="a cloud model is set", ollama=[evil, "qwen3.5:2b"], loaded=[evil], model=evil
    )
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev(SROWS % "#llm-model-board"),
            ev("!!document.querySelector('#llm-model-board .kr-row .st-alert')"),
            ev("document.querySelectorAll('#s-llm img').length"),
            ev("document.querySelector('#llm-model .lm-on .lm-name').textContent"),
            ev("document.querySelector('#llm-runner').textContent.includes('" + evil + "')"),
        ],
    )
    clean(out)
    assert out["v"][0][0]["label"] == "Not used: a cloud model is set" and out["v"][1] is True
    assert out["v"][2] == 0 and out["v"][3] == evil and out["v"][4] is True


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_no_models_yet_says_so_and_draws_no_card(tmp_path, url):
    out = llm_page(
        tmp_path,
        url,
        llm_payload(ollama=[], models=[], model=None),
        [
            ev("document.querySelector('#llm-model-board .kr-label').textContent"),
            ev("document.querySelectorAll('#llm-model, .lm-card').length"),
        ],
    )
    clean(out)
    assert out["v"] == [
        "No models installed yet. Download an Ollama model below, or set one up under Setup, Local model.",
        0,
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_download_board_fills_the_name_confirms_with_size_and_source_and_pulls(tmp_path, url):
    sized = "(o) => ({name: JSON.parse(o.body).name, bytes: 6e9, size: 'about 6 GB', source: 'ollama.com'})"
    out = llm_page(
        tmp_path,
        url,
        llm_payload(),
        [
            ev(SROWS % "#llm-download"),
            click("#llm-download .kr-acts .k-btn"),
            until_skip(  # filled, and 24 characters wide (the width settles after a layout pass)
                "document.querySelector('#llm-pull').value !== '' && document.querySelector('#llm-pull').getBoundingClientRect().width >= 200"
            ),
            ev(
                "[document.querySelector('#llm-pull').value, document.activeElement.id, document.querySelector('#llm-pull').getAttribute('placeholder'), document.querySelector('#llm-pull').getBoundingClientRect().width]"
            ),
            ev(
                "[document.querySelector('#llm-more') && document.querySelector('#llm-more').hidden, document.querySelector('.st-more').getAttribute('aria-expanded')]"
            ),
            click(".st-more"),
            until_skip(  # open, and the chevron has turned
                "document.querySelector('.st-more').getAttribute('aria-expanded') === 'true' && !['none', 'matrix(1, 0, 0, 1, 0, 0)'].includes(getComputedStyle(document.querySelector('.st-more .st-chev')).transform)"
            ),
            ev(
                "[document.querySelector('.st-more').getAttribute('aria-expanded'), getComputedStyle(document.querySelector('.st-more .st-chev')).transform, "
                + SROWS.replace("%s", "#llm-more")
                + "]"
            ),
            click("#llm-more .kr-row:nth-of-type(2) button"),
            wait(200),
            ev("[document.querySelector('#llm-pull').value, document.activeElement.id]"),
            {
                "op": "eval",
                "js": "(() => { const i = document.querySelector('#llm-pull'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(i, ''); i.dispatchEvent(new Event('input', {bubbles: true})); i.focus(); return 1; })()",
            },
            key("Enter", "Enter", 13),
            wait(200),
            ev("[window.__posts.length, " + TOASTS + "]"),
            click("#llm-pull-row .kr-acts button"),
            wait(300),
            ev("[window.__posts, " + TOASTS + "]"),
        ],
        fnstub("/api/llm/size", sized),
        stub("/api/llm/pull", {"job": True}),
    )
    clean(out)
    v = out["v"]
    rows = v[0]
    assert (
        rows[0]["label"] == "This computer"
        and rows[0]["value"] == "8 GB of graphics memory (NVIDIA): Qwen 3.5 2B suits it"
    )
    assert rows[0]["buttons"] == [
        ["Use qwen3.5:2b (about 2 GB)", "secondary", None]
    ]  # models are installed: the one primary of the page is not a download
    assert (
        v[1][0] == "qwen3.5:2b"
        and v[1][1] == "llm-pull"
        and v[1][2] == "qwen3.5:4b"
        and v[1][3] >= 200
    )  # "Use" fills the name and moves focus to it; 24 characters wide
    assert v[2][1] == "false"
    assert v[3][0] == "true" and v[3][1] not in (
        "none",
        "matrix(1, 0, 0, 1, 0, 0)",
    )  # the chevron turned
    more = v[3][2]
    assert [r["label"] for r in more] == ["Qwen 3.5 4B", "Qwen 3.5 9B"] and more[0][
        "value"
    ] == "about 3 GB"
    assert more[0]["detail"].startswith(
        "Better one-line summaries. Larger: slower to download and needs a strong laptop"
    )
    assert more[1]["buttons"] == [["Use qwen3.5:9b (about 6 GB)", "secondary", None]]
    assert v[4] == ["qwen3.5:9b", "llm-pull"]
    assert v[6] == [0, []]  # Enter does nothing
    assert v[7] == [[], ["Type a model name first."]]  # an empty name: a toast and nothing sent


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_pull_confirm_names_the_model_size_and_source_and_download_starts_the_job(
    tmp_path, url
):
    sized = "(o) => ({name: JSON.parse(o.body).name, bytes: 6e9, size: 'about 6 GB', source: 'ollama.com'})"
    setname = "(() => { const i = document.querySelector('#llm-pull'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, ' qwen3.5:9b '); i.dispatchEvent(new Event('input', {bubbles: true})); return 1; })()"
    out = llm_page(
        tmp_path,
        url,
        llm_payload(),
        [
            {"op": "eval", "js": setname},
            click("#llm-pull-row .kr-acts button"),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, [...document.querySelectorAll('.dialog-actions button')].map((b) => b.textContent), window.__posts]"
            ),
            click("#confirm-ok"),
            wait(400),
            ev("window.__posts"),
        ],
        fnstub("/api/llm/size", sized),
        stub("/api/llm/pull", {"job": True}),
    )
    clean(out)
    assert out["v"][2] == [
        "Download qwen3.5:9b?",
        "about 6 GB, from ollama.com.",
        ["Cancel", "Download"],
        [["/api/llm/size", {"name": "qwen3.5:9b"}]],
    ]
    assert out["v"][3] == [
        ["/api/llm/size", {"name": "qwen3.5:9b"}],
        ["/api/llm/pull", {"name": "qwen3.5:9b"}],
    ]


# ---- accessibility, motion, screenshots for ----

# the picks' Undo toasts (they stay) sit at the corner over the Download button on a taller runner: a person closes them first
CLOSE_TOASTS = {
    "op": "eval",
    "js": "document.querySelectorAll('.toast-x').forEach((b) => b.click()); 0",
    "skip": True,
}

LLM_STATES = {
    "full": llm_payload(
        model="qwen/qwen3.5-2b",
        runner="lmstudio",
        lms="C:\\lms.exe",
        server_port=1234,
        loaded=["qwen/qwen3.5-2b"],
        enabled=True,
        background_model="qwen3.5:2b",
    ),
    "nothing-chosen": llm_payload(model=None),
    "nothing-installed": llm_payload(
        ollama=None,
        ollama_state="not_installed",
        models=[],
        model=None,
        hardware=None,
        recommend=None,
        sizes=[],
    ),
    "error-and-missing-background": llm_payload(
        error="a cloud model is set", background_model="gone-model:1b"
    ),
    "not-available": {"available": False},
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(LLM_STATES))
def test_every_llm_state_passes_the_accessibility_harness(tmp_path, url, state):
    init = setup(None, stub("/api/llm", LLM_STATES[state]))
    report = check_a11y(
        url + "#llm", tmp_path, ready_js="!!document.querySelector('#s-llm .st-panel')", init=init
    )
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_llm_overlays_and_open_states_pass_axe_in_light_and_dark(tmp_path, url):
    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}]
    sized = "(o) => ({name: 'qwen3.5:9b', bytes: 6e9, size: 'about 6 GB', source: 'ollama.com'})"
    setname = "(() => { const i = document.querySelector('#llm-pull'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, 'qwen3.5:9b'); i.dispatchEvent(new Event('input', {bubbles: true})); return 1; })()"
    steps += axe_both(
        [click("#llm-model .lm-card:nth-child(2) [role=radio]"), wait(300)],
        [click("#llm-model .lm-card:nth-child(1) [role=radio]"), wait(300)],
    )
    steps += axe_both([click(".st-more"), wait(400)])
    steps += axe_both(
        [
            {"op": "eval", "js": setname},
            CLOSE_TOASTS,
            wait(500),
            click("#llm-pull-row .kr-acts button"),
            until(DIALOG_OPEN),
        ],
        [key("Escape", "Escape", 27), wait(400)],
    )
    steps += axe_both([click("#llm-on [role=switch]"), until("!!document.querySelector('.saved')")])
    steps += axe_both(
        [{"op": "viewport", "w": 320, "h": 800}, wait(300)],
        [{"op": "viewport", "w": 1440, "h": 900}],
    )
    out = llm_page(
        tmp_path,
        url,
        llm_payload(background_model="gone-model:1b"),
        steps,
        fnstub("/api/llm/size", sized),
    )
    clean(out)
    found = [x for x in out["v"] if isinstance(x, list)]
    assert len(found) == 10 and all(x == [] for x in found), str(found)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_any_llm_action_under_reduced_motion(tmp_path, url):
    none = ev(
        "document.getAnimations().filter((a) => !/^edge-[tb]$/.test(a.animationName || '')).filter((a) => !a.effect || !a.effect.getKeyframes().every((k) => Object.keys(k).every((p) => /^(offset|easing|composite|computedOffset|opacity|backgroundColor|color|borderColor|outlineColor|fill|stroke)$/.test(p)))).map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
    sized = "(o) => ({name: 'qwen3.5:9b', bytes: 6e9, size: 'about 6 GB', source: 'ollama.com'})"
    out = llm_page(
        tmp_path,
        url,
        llm_payload(),
        [
            click("#llm-model .lm-card:nth-child(2) [role=radio]"),
            wait(400),
            none,
            click("#llm-model .lm-card:nth-child(1) [role=radio]"),
            wait(400),
            none,
            click(".st-more"),
            wait(500),
            none,
            click(".st-more"),
            wait(500),
            none,
            click("#llm-model .lm-card:nth-child(2) [role=radio]"),
            wait(500),
            none,
            click("#llm-on [role=switch]"),
            wait(500),
            none,
            click("#llm-download .kr-acts .k-btn"),
            wait(300),
            CLOSE_TOASTS,
            wait(500),
            click("#llm-pull-row .kr-acts button"),
            until(DIALOG_OPEN),
            none,
            key("Escape", "Escape", 27),
            wait(500),
            none,
        ],
        fnstub("/api/llm/size", sized),
        reduced=True,
    )
    clean(out)
    lists = [x for x in out["v"] if isinstance(x, list)]
    assert len(lists) == 8 and all(x == [] for x in lists), lists


# ---- the llm source: one fetch path (post and job), the plainest kit ----


def test_the_llm_screen_uses_the_settings_row_post_and_job_only():
    t = (SRC / "screens" / "llm.tsx").read_text(encoding="utf-8")
    assert (
        "<Row " not in t and "fetch(" not in t and "api(" not in t
    )  # no second way to ask the app
    for route in (
        "/api/llm/settings",
        "/api/llm/load",
        "/api/llm/test",
        "/api/llm/size",
        "/api/llm/pull",
    ):
        assert route in t


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(LLM_STATES))
def test_screenshots_of_the_llm_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    full = {"op": "viewport", "w": 1440, "h": 2400}
    steps = []
    for scheme in ("light", "dark"):
        for w, h in ((1440, 2200), (320, 4200)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"llm-{state}-{scheme}-{w}.png")},
            ]
    out = llm_page(tmp_path, url, LLM_STATES[state], [full, *steps])
    clean(out)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", ["local-only", "egress-on"])
def test_screenshots_of_the_egress_dialog(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = eg_payload(registry(state == "egress-on", state == "egress-on"))
    steps = []
    for scheme in ("light", "dark"):
        for w, h in ((1440, 900), (320, 700)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(300),
                {"op": "shot", "path": str(SHOTS / f"egress-badge-{state}-{scheme}-{w}.png")},
            ]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 900), (320, 700)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                *OPEN,
                {"op": "shot", "path": str(SHOTS / f"egress-dialog-{state}-{scheme}-{w}.png")},
                *ESC,
            ]
    out = page(tmp_path, url, setup(p), steps)
    clean(out)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_of_the_shared_parts_and_the_toast_in_a_dialog(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    steps = []
    for scheme in ("light", "dark"):
        for w, h in ((1440, 1100), (320, 1400)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(300),
                {"op": "shot", "path": str(SHOTS / f"parts-{scheme}-{w}.png")},
            ]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 900), (320, 700)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                *OPEN,
                ev("document.getElementById('st-error').click(); 0"),
                wait(500),
                {"op": "shot", "path": str(SHOTS / f"toast-in-dialog-{scheme}-{w}.png")},
                *ESC,
            ]
    out = page(
        tmp_path, url, setup(), steps, hash_=LAB, ready="!!document.querySelector('#st-sheet')"
    )
    clean(out)
