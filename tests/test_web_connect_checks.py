# ruff: noqa: E501, F811
"""Connect AI apps in the real browser: agent profiles, hostile text, a11y, motion and sources.
Part 2 of 2; the shared setup is in _web_connect_helpers.py."""

import json
import os
from pathlib import Path

import pytest
from _web_connect_helpers import (
    DEFAULTS,
    DONE,
    GEN,
    SKILL_URL,
    UNDO_BTN,
    cb,
    connect_payload,
    cpage,
    pack,
    tgt,
)
from _web_egress_helpers import clean, setup
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    url,
    wait,
)
from _web_status_helpers import fnstub, job_ended, stub
from a11y_harness import AXE, check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

from keepfold import access

pytestmark = pytest.mark.usefixtures("home", "fakes")


ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src"


SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3ccon-shots"))


HOSTILE = "<img src=x onerror=alert(1)> [[secret]] ![x](http://e.x/a.png)"


ADV = click("#connect-advanced .st-more")  # the agent profiles sit under the folded Advanced line


# ---- Agent profiles ----

PROFILE_TITLES = [
    "Apps whose name contains “claude”",
    "Apps whose name contains “cursor”",
    "Apps whose name contains “lmstudio”",
    "Any other app",
]


SCOPE_WORDS = ["everything except private" if s == "all" else s for s in access.SCOPES]


BOXES = "[...document.querySelectorAll('#connect-profiles [role=checkbox]')].map((b) => [b.getAttribute('aria-label'), b.getAttribute('aria-checked')])"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_agent_profiles_are_a_table_with_row_and_column_headers_and_every_box_posts_the_whole_set_once(
    tmp_path, url
):
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ADV,
            wait(300),
            ev(
                "(() => { const t = document.querySelector('#connect-profiles table'); return [[...t.querySelectorAll('thead th[scope=col]')].map((h) => h.textContent), [...t.querySelectorAll('tbody th[scope=row]')].map((h) => h.firstChild.textContent), [...t.querySelectorAll('tbody th[scope=row]')].map((h) => h.querySelector('.soft').textContent), t.closest('[role=region]').getAttribute('aria-label'), document.querySelectorAll('#connect-profiles fieldset').length]; })()"
            ),
            ev(BOXES),
            click(
                "#connect-profiles [role=checkbox][aria-label='Apps whose name contains “cursor”: core']"
            ),
            wait(300),
            ev(
                "[window.__posts, !!document.querySelector('#connect-profiles .saved'), document.querySelector('#connect-profiles .saved') && document.querySelector('#connect-profiles .saved').closest('.cn-pbox').querySelector('[role=checkbox]').getAttribute('aria-label')]"
            ),
            click("#connect-profiles [role=checkbox][aria-label='Any other app: core']"),
            wait(300),
            ev("window.__posts.length"),
            ev("window.__posts[1][1].unknown"),
            ev(
                "[...document.querySelectorAll('#connect-profiles .cn-foot')].map((p) => p.textContent)"
            ),
            ev("document.querySelector('#connect-profiles .st-note').textContent"),
        ],
    )
    clean(out)
    v = out["v"]
    heads, rows, subs, region, fs = v[0]
    assert heads == ["Rule", *SCOPE_WORDS]  # the corner has a hidden name
    assert (
        rows == PROFILE_TITLES
        and subs
        == ["The first name that matches the app wins."] * 3 + ["Apps no name above matches."]
        and region == "Agent profiles table"
        and fs == 0
    )
    boxes = dict(v[1])
    assert len(v[1]) == 4 * len(access.SCOPES) and len(boxes) == len(
        v[1]
    )  # a box per rule and scope, each named "<title>: <scope>"
    assert (
        boxes["Apps whose name contains “claude”: everything except private"] == "true"
        and boxes["Apps whose name contains “cursor”: coding"] == "true"
        and boxes["Any other app: core"] == "true"
        and boxes["Any other app: personal"] == "false"
    )
    posted, saved, where = v[2]
    assert (
        len(posted) == 1
        and posted[0][0] == "/api/profiles"
        and set(posted[0][1]) == {"profiles", "unknown"}
    )  # the whole set, once
    assert posted[0][1]["profiles"][1] == {
        "match": "cursor",
        "scopes": ["coding", "core"],
    } and posted[0][1]["unknown"] == ["core"]
    assert (
        saved is True and where == "Apps whose name contains “cursor”: core"
    )  # the Saved mark sits beside the box that changed
    assert (
        v[3] == 2 and v[4] == []
    )  # one post per box; the second built on the first (unknown lost "core")
    assert v[5] == [
        "core: your pinned lines. projects: your project pages. learning: also the teaching contract. Each other scope: that section of your preferences. personal: your profile, goals, journal, people and past chats.",
        "Private pages never go to an AI app over MCP, under any profile.",
    ]
    assert v[6] == "what each AI app may read"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_failed_profile_save_puts_the_box_back_and_under_720_px_each_rule_is_a_fieldset(
    tmp_path, url
):
    boom = {"status": 400, "json": {"error": "boom /api/profiles"}}
    label = "Apps whose name contains “cursor”: core"
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ADV,
            wait(300),
            {
                "op": "eval",
                "js": "window.__stub['/api/profiles'] = " + json.dumps(boom) + "; 0",
                "skip": True,
            },
            click(f"#connect-profiles [role=checkbox][aria-label='{label}']"),
            wait(500),
            ev(
                f"[document.querySelector(\"#connect-profiles [role=checkbox][aria-label='{label}']\").getAttribute('aria-checked'), "
                + TOASTS
                + ", document.querySelectorAll('#connect-profiles .saved').length]"
            ),
            {
                "op": "eval",
                "js": "window.__stub['/api/profiles'] = {profiles: {}}; window.__posts.length = 0; 0",
                "skip": True,
            },
            click(
                "#connect-profiles [role=checkbox][aria-label='Any other app: everything except private']"
            ),
            wait(300),
            ev("window.__posts[0][1]"),
            {"op": "viewport", "w": 600, "h": 900},
            wait(400),
            ev(
                "[document.querySelectorAll('#connect-profiles table').length, [...document.querySelectorAll('#connect-profiles fieldset legend')].map((l) => l.textContent), document.querySelectorAll('#connect-profiles fieldset')[1].querySelector('p').textContent, [...document.querySelectorAll('#connect-profiles fieldset')[1].querySelectorAll('label')].map((l) => l.textContent.replace('Saved', ''))]"
            ),
            ev(BOXES),
            click(
                "#connect-profiles [role=checkbox][aria-label='Apps whose name contains “claude”: core']"
            ),
            wait(300),
            ev("window.__posts.at(-1)[1].profiles[0].scopes"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        "false",
        ["boom /api/profiles"],
        0,
    ]  # the box went back, an error toast, and no Saved mark
    assert v[1]["unknown"] == ["core", "all"] and v[1]["profiles"][1]["scopes"] == [
        "coding"
    ]  # the failed change is not in the next post
    n, legends, sub, labels = v[2]
    assert (
        n == 0
        and legends == PROFILE_TITLES
        and sub == "The first name that matches the app wins."
        and labels == SCOPE_WORDS
    )
    assert len(v[3]) == 4 * len(access.SCOPES) and (
        "Apps whose name contains “claude”: core",
        "false",
    ) in [tuple(b) for b in v[3]]  # the same names narrow
    assert v[4] == ["all", "core"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_everything_the_server_says_is_text_a_hostile_name_file_snippet_note_pack_or_rule_draws_nothing_live(
    tmp_path, url
):
    h = HOSTILE
    p = connect_payload(
        targets=[
            tgt(
                "claude-desktop",
                h,
                connected=True,
                paste=h,
                note=h,
                files=[h],
                snippet=h,
                error=h,
                undo=[{"file": h, "backup": "x", "when": h}],
            )
        ],
        skill_stale=[h],
        skill_url=SKILL_URL,
        packs=[
            {
                "id": "general",
                "sizes": [
                    {"chars": 1500, "text": h, "hash": "0" * 16, "changed": False},
                    {"chars": 5000, "text": h, "hash": "1" * 16, "changed": False},
                ],
            }
        ],
        profiles={"profiles": [{"match": h, "scopes": ["all"]}], "unknown": []},
    )
    out = cpage(
        tmp_path,
        url,
        p,
        [
            click("#connect-apps .st-more"),
            wait(350),
            click(f"{GEN} .cn-text-trigger"),
            wait(350),
            click("#connect-apps .kr-acts button:last-of-type"),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelectorAll('main img, .dialog img').length, [...document.querySelectorAll('main .body a[href]')].map((a) => a.getAttribute('href')), typeof window.x, document.querySelector('#connect-apps .kr-head span[id$=\"-l\"]').textContent, document.querySelector('#connect-apps .cn-panel pre').textContent, document.querySelector('#pack-general textarea').value, document.querySelector('.dialog .cn-chg').textContent.includes('<img src=x'), [...document.querySelectorAll('#connect-profiles tbody th')].map((t) => t.firstChild.textContent), document.querySelectorAll('main [onerror]').length]"
            ),
        ],
        ready="!!document.querySelector('#connect-apps')",
    )
    clean(out)
    n, hrefs, x, label, pre, area, dialog, rules, onerror = out["v"][1]
    assert n == 0 and hrefs == [] and x == "undefined" and onerror == 0
    assert (
        label == h
        and pre == h
        and area == h
        and dialog is True
        and rules == [f"Apps whose name contains “{h}”", "Any other app"]
    )


# ---- accessibility: the P2-2 harness on every state, axe on every overlay and open fold ----

NOTHING = connect_payload(
    targets=[tgt("cursor", "Cursor", detected=False), tgt("zed", "Zed", detected=False)],
    packs=[pack("general", empty=True)],
)


STATES = {
    "full": connect_payload(),
    "no-notes-folder": connect_payload(vault=False, packs=None, profiles=None, scopes=None),
    "nothing-found": NOTHING,
    "skill-missing-and-stale": connect_payload(
        skill_zip_found=False,
        skill_stale=[
            "The copy in C:\\Users\\me\\.claude\\skills is 0.6.1; this Keepfold is 0.7.0."
        ],
    ),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_connect_state_passes_the_accessibility_harness(tmp_path, url, state):
    init = setup(None, stub("/api/connect", STATES[state]), *DEFAULTS)
    report = check_a11y(
        url + "#connect", tmp_path, ready_js="!!document.querySelector('#connect-apps')", init=init
    )
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_connect_overlays_and_open_folds_pass_axe_in_light_and_dark_at_both_widths(
    tmp_path, url
):
    from _web_egress_helpers import axe_both

    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}]
    folds = [
        click("#connect-apps .cn-t[data-id=claude-code] .st-more"),
        click(f"{GEN} .cn-text-trigger"),
        wait(500),
    ]
    steps += axe_both([wait(300)]) + axe_both(folds)
    steps += axe_both(
        [
            click("#connect-apps .st-head .k-btn"),
            until(DIALOG_OPEN),
        ],
        [key("Escape", "Escape", 27), wait(500)],
    )
    steps += axe_both(
        [click(UNDO_BTN), until(DIALOG_OPEN)],
        [key("Escape", "Escape", 27), wait(500)],
    )
    steps += [ADV, wait(300)]
    steps += axe_both(
        [click("#connect-profiles [role=checkbox]"), until("!!document.querySelector('.saved')")]
    )
    steps += (
        [{"op": "viewport", "w": 320, "h": 800}, wait(400)]
        + axe_both(folds[:1])
        + axe_both(
            [
                click("#connect-apps .st-head .k-btn"),
                until(DIALOG_OPEN),
            ],
            [key("Escape", "Escape", 27), wait(500)],
        )
    )
    steps += axe_both([click("#connect-profiles [role=checkbox]"), wait(300)])
    steps += [{"op": "viewport", "w": 1440, "h": 900}]
    out = cpage(tmp_path, url, connect_payload(), steps)
    clean(out)
    found = [x for x in out["v"] if isinstance(x, list)]
    assert len(found) == 16 and all(x == [] for x in found), found


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_any_connect_action_under_reduced_motion(tmp_path, url):
    # reduced motion keeps the fades (opacity and colours, 120 ms) and drops everything that moves: any other animation or transition is a failure
    none = ev(
        "document.getAnimations().filter((a) => !/^edge-[tb]$/.test(a.animationName || '')).filter((a) => !(a instanceof CSSTransition) || !/^(opacity|background-color|color|border-color|outline-color|fill|stroke)$/.test(a.transitionProperty))"
        ".map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
    base = connect_payload()
    done = job_ended("Connecting AI apps", "connect", result=DONE)
    after = {
        **base,
        "targets": [
            base["targets"][0],
            {**base["targets"][1], "stale": False},
            *base["targets"][2:],
        ],
    }
    more = fnstub(
        "/api/connect/apply",
        "() => { window.__stub['/api/job'] = "
        + json.dumps(done)
        + "; window.__stub['/api/connect'] = "
        + json.dumps(after)
        + "; return {job: true}; }",
    )
    out = cpage(
        tmp_path,
        url,
        base,
        [
            click(cb("claude-code")),
            wait(300),
            none,
            click("#connect-apps .cn-t[data-id=claude-code] .st-more"),
            wait(500),
            none,
            click("#connect-apps .st-head .k-btn"),
            until(DIALOG_OPEN),
            none,
            click("#confirm-ok"),
            until("!!document.querySelector('#connect-last')", 6000),
            wait(700),
            none,
            click(UNDO_BTN),
            until(DIALOG_OPEN),
            none,
            key("Escape", "Escape", 27),
            wait(500),
            none,
            click(f"{GEN} .st-chips button:nth-of-type(2)"),
            wait(300),
            none,
            click(f"{GEN} .cn-text-trigger"),
            wait(500),
            none,
            click(f"{GEN} .kr-acts button"),
            wait(500),
            none,
            click("#connect-profiles [role=checkbox]"),
            wait(500),
            none,
            click("#connect-see [role=switch]"),
            wait(300),
            none,
        ],
        more,
        reduced=True,
    )
    clean(out)
    lists = [x for x in out["v"] if isinstance(x, list)]
    assert len(lists) == 11 and all(x == [] for x in lists), lists


# ---- the page against the real server, and the source ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_page_against_the_real_server(tmp_path, url, live):
    """No stub: GET /api/connect is the server's own answer (targets.describe on this machine's fake home)."""
    out = run_page(
        tmp_path,
        url + "#connect",
        [
            READY,
            until("!!document.querySelector('#connect-apps')", 20000),
            wait(300),
            ev("[...document.querySelectorAll('main .st-panel h2')].map((h) => h.textContent)"),
            ev("document.querySelectorAll('#connect-apps .cn-t').length"),
            ev("document.querySelectorAll('#connect-apps .cn-t [role=checkbox]').length"),
            ev("document.querySelectorAll('#connect-missing li').length"),
        ],
        init=[STUB, "delete window.__stub['/api/status']; 0"],
        limit=150,
    )
    clean(out)
    boards, rows, boxes, missing = out["vals"][-4:]
    assert (
        boards[:5]
        == [
            "Before you connect an app",
            "AI apps",
            "Paste this into your agent",
            "What cloud AI apps see",
            "Claude Desktop skill",
        ]
        and rows + missing
        > 0  # the apps on this computer are rows, the rest are the folded group of names
        and boxes == rows
    )


def test_the_connect_source_has_no_html_sinks_no_style_strings_one_way_to_ask_the_app_and_the_id_switch_only_here():
    t = (SRC / "screens" / "connect.tsx").read_text(encoding="utf-8")
    for bad in (
        "innerHTML",
        "dangerouslySetInnerHTML",
        "eval(",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "fetch(",
        "api(",
        "<style",
        "N/A",
    ):
        assert bad not in t, bad
    assert "transition: none" not in t and 'style="' not in t and "<Row " not in t
    for route in (
        "/api/connect/plan",
        "/api/connect/apply",
        "/api/connect/undo",
        "/api/privacy",
        "/api/connect/copied",
        "/api/profiles",
        "/api/open",
        "/api/app/move",
    ):
        assert route in t, route
    # test_app_js.py :2427: the skill zip's path has Copy beside it and the steps name the Code execution switch; the old order of a Connect job stays
    assert (
        "text={() => d.skill_zip}" in t
        and "First turn on Code execution and file creation on that page, then upload" in t
    )
    # :3311 the ID switch lives on Connect, not on Browsing: its words are in exactly one source
    words = [
        f.name
        for f in SRC.rglob("*.tsx")
        if "Hide ID numbers from cloud AI apps" in f.read_text(encoding="utf-8")
    ]
    assert words == ["connect.tsx"]
    # :3179 a finished connect job clears the "your AI apps still use the old folder" flag; the vault screen owns it
    assert "j.section === 'connect') vc.set({ reconnect: false })" in (
        SRC / "screens" / "vault.tsx"
    ).read_text(encoding="utf-8")
    assert not (SRC / "reconnect.ts").exists()
    css = (SRC / "screens" / "connect.css").read_text(encoding="utf-8")
    assert "transition: none" not in css and "vermilion" not in css


# ---- screenshots ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    wide = [(1440, 3000), (375, 5200), (320, 5600)]

    def modes(name, open_steps, p, widths=wide, close=()):
        steps = []
        for scheme in ("light", "dark"):
            for w, h in widths:
                steps += [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": scheme}],
                    },
                    {"op": "viewport", "w": w, "h": h},
                    wait(300),
                ]
                steps += list(open_steps) + [
                    wait(350),
                    {"op": "shot", "path": str(SHOTS / f"{name}-{scheme}-{w}.png")},
                    *close,
                ]
        out = cpage(tmp_path, url, p, steps)
        clean(out)

    modes("apps-and-boards", [], connect_payload())
    modes("nothing-found", [], NOTHING, widths=[(1440, 1800), (375, 2600)])
    modes("no-notes-folder", [], STATES["no-notes-folder"], widths=[(1440, 1400), (375, 2200)])
    modes(
        "changes-open",
        [
            click("#connect-apps .cn-t[data-id=claude-code] .st-more"),
            click("#connect-apps .cn-t[data-id=claude-desktop] .st-more"),
            click(f"{GEN} .cn-text-trigger"),
            wait(400),
        ],
        connect_payload(),
    )
    dlg = [
        click("#connect-apps .st-head .k-btn"),
        until(DIALOG_OPEN),
    ]
    modes(
        "apply-dialog",
        dlg,
        connect_payload(),
        widths=[(1440, 900), (375, 800)],
        close=[key("Escape", "Escape", 27), wait(500)],
    )
    undo = [click(UNDO_BTN), until(DIALOG_OPEN)]
    modes(
        "undo-dialog",
        undo,
        connect_payload(),
        widths=[(1440, 900), (375, 800)],
        close=[key("Escape", "Escape", 27), wait(500)],
    )
    toast = [click(f"{GEN} .kr-acts button"), wait(600)]
    modes(
        "copy-blocked",
        [{"op": "eval", "js": "window.__clip = 'no'; 0", "skip": True}] + toast,
        connect_payload(),
        widths=[(1440, 1100), (375, 1100)],
    )
    modes(
        "profile-saved", [click("#connect-profiles [role=checkbox]"), wait(300)], connect_payload()
    )


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_EVAL"), reason="debug only")
def test_debug_eval(tmp_path, url):
    steps = (
        [wait(400)]
        + (
            [click(os.environ["KEEPFOLD_CLICK"]), wait(500)]
            if os.environ.get("KEEPFOLD_CLICK")
            else []
        )
        + [ev(j) for j in os.environ["KEEPFOLD_EVAL"].split(";;")]
    )
    out = cpage(tmp_path, url, connect_payload(), steps)
    print("RESULT", json.dumps(out["v"], indent=1), out["errors"], out["csp"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_short_summary_leads_and_the_profiles_and_history_are_folded_under_advanced(
    tmp_path, url
):
    """Before the apps: what a connected app can read, what it cannot, and what Apply changes. The agent profiles and the borrowed-this-week
    history sit under one folded Advanced line, still in the page for a screen reader."""
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            ev("[...document.querySelectorAll('#connect-summary dt')].map((d) => d.textContent)"),
            ev(
                "document.querySelector('#connect-summary .st-foldtrigger').getAttribute('aria-expanded')"
            ),
            ev(
                "(() => { const h = [...document.querySelectorAll('main .st-panel h2')].map((x) => x.textContent); return [h[0], h.indexOf('AI apps') > 0]; })()"
            ),
            ev(
                "(() => { const a = document.querySelector('#connect-advanced'); const tr = a.querySelector('.st-more'); return [tr.textContent, tr.getAttribute('aria-expanded'), !!a.querySelector('#connect-profiles'), !!a.querySelector('#connect-ledger'), a.querySelector('#connect-profiles').offsetParent === null]; })()"
            ),
            click("#connect-advanced .st-more"),
            wait(300),
            ev("document.querySelector('#connect-profiles').offsetParent !== null"),
        ],
    )
    clean(out)
    terms, summary, lead, fold, opened = out["v"]
    assert terms == ["What a connected app can read", "What it cannot read", "What Apply changes"]
    assert summary == "false"  # the explainer starts closed, whether or not an app is connected
    assert lead == ["Before you connect an app", True]
    assert fold == ["Advanced: profiles and history", "false", True, True, True]
    assert opened is True


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshot_of_connect_desktop_light(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = cpage(
        tmp_path,
        url,
        connect_payload(),
        [
            {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "light"}]},
            {"op": "viewport", "w": 1440, "h": 1400},
            wait(500),
            {"op": "shot", "path": str(SHOTS / "connect-light-1440.png")},
        ],
    )
    clean(out)
