# ruff: noqa: E501, F811
"""Status in the real browser: a11y, axe, motion, sources, shots, help cells and Appearance.
Part 3 of 3; the shared setup is in _web_status_helpers.py."""

import json
import os
import re
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    READY,
    STUB,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    url,
    wait,
)
from _web_status_helpers import (
    FULL,
    GO_BACK,
    HOTKEY,
    NEWS,
    ROW_BAD,
    ROW_OFF,
    ROW_STALE,
    ROW_VAULT,
    UPDATE,
    apage,
    clean,
    page,
    payload,
    setup,
    stub,
)
from a11y_harness import AXE, check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src"


SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3bstat-shots"))


STATES = {
    "everything": (FULL, {}),
    "first-run": (payload(first_run=True, rows=[]), {}),
    "empty": (payload(rows=[]), {}),
    "browser-no-hotkey": (payload(), {"hotkey": {**HOTKEY, "desktop": False}}),
    "hotkey-taken": (payload(), {"hotkey": {**HOTKEY, "key": "ctrl+alt+k", "taken": True}}),
    "personal-edition": (payload(), {"/api/business": {"edition": "personal"}}),
    "dev-update-command": (
        payload(
            update={
                **UPDATE,
                "mode": "dev",
                "ready": {
                    "version": "0.7.0",
                    "mode": "dev",
                    "command": "uv tool upgrade keepfold",
                    "notes_url": "https://example.com/notes",
                },
            }
        ),
        {},
    ),
    "uninstall-app": (payload(update={**UPDATE, "mode": "app"}), {}),
    "long-unbreakable-values": (
        payload(
            rows=[{**ROW_VAULT, "value": "D:\\" + "Notes\\" * 20 + "vault", "detail": "x" * 90}]
        ),
        {},
    ),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_status_state_passes_the_accessibility_harness(tmp_path, url, state):
    p, extra = STATES[state]
    hotkey = extra.pop("hotkey", HOTKEY)
    report = check_a11y(
        url + "#status",
        tmp_path,
        ready_js="!!document.querySelector('#computer')",
        init=setup(p, hotkey=hotkey, **extra),
    )
    assert report["problems"] == [], report["problems"]


# axe audits the settled page: an entrance fade still running under load reads every text as low contrast
AXE_RUN = "(document.getAnimations().forEach((a) => { const t = a.effect && a.effect.getComputedTiming(); if (t && t.endTime !== Infinity) a.finish(); }), axe.run(document, {resultTypes: ['violations']}).then((x) => x.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' ' + v.nodes.map((n) => n.target.join(' ')).join(';'))))"


DARK = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "dark"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


LIGHT = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "light"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_overlays_and_open_states_pass_axe_in_light_and_dark(tmp_path, url):
    """Each thing that opens over or inside Status: the Go back dialog, the hold dialog, the key select's list, the exact-time tooltip, the
    Where Keepfold connects list, the blocked-copy text box, the Saved mark."""
    p = payload(rows=[ROW_STALE], update={**UPDATE, "mode": "app", "previous": "0.6.3"})
    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}]
    for _name, open_steps, close_steps in [
        (
            "go-back dialog",
            [click(GO_BACK), until(DIALOG_OPEN)],
            [key("Escape", "Escape", 27), wait(400)],
        ),
        (
            "uninstall dialog",
            [
                ev(
                    "document.querySelector('#updates .pad button').click(); 0"
                ),  # a bare activation (a screen reader) asks in the dialog; a real click is a short press of the hold button
                until(DIALOG_OPEN),
            ],
            [key("Escape", "Escape", 27), wait(400)],
        ),
        (
            "tooltip",
            [
                ev("document.querySelector('#row-history .kr-time').focus(); 0"),
                wait(800),
                until("!!document.querySelector('.tip')"),
            ],
            [ev("document.activeElement.blur(); 0"), wait(200)],
        ),
        ("connects list", [click("#connects .st-foldtrigger"), wait(300)], []),
        (
            "copy fallback",
            [
                ev("window.__clip = 'blocked'; 0"),
                click("#report .kr-acts button"),
                until("!!document.querySelector('#report textarea')"),
                wait(200),
            ],
            [],
        ),
        (
            "saved mark",
            [click("#chat-import [role=switch]"), until("!!document.querySelector('.saved')")],
            [],
        ),
    ]:
        for scheme, mode in (("light", LIGHT), ("dark", DARK)):
            if scheme == "light":
                steps += open_steps
            steps += [mode, wait(150), ev(AXE_RUN)]
        steps += [LIGHT] + close_steps
    steps = list(steps)
    out = page(tmp_path, url, setup(p, stub("/api/app/chat-import", {})), steps)
    clean(out)
    found = [v for v in out["v"] if isinstance(v, list)]
    assert len(found) == 12 and all(v == [] for v in found), found


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_any_action_under_reduced_motion(tmp_path, url):
    """Under prefers-reduced-motion: reduce, document.getAnimations() is empty once an action settles (Check again, a checkbox, the select,
    a dialog, Got it on the What's new sheet (first: it covers the page), the connects list, a busy button)."""
    p = payload(
        rows=[ROW_STALE],
        whats_new={"show": [NEWS], "current": NEWS},
        update={**UPDATE, "previous": "0.6.3"},
    )
    none = ev(
        "document.getAnimations().filter((a) => !/^edge-[tb]$/.test(a.animationName || '')).filter((a) => !a.effect || !a.effect.getKeyframes().every((k) => Object.keys(k).every((p) => /^(offset|easing|composite|computedOffset|opacity|backgroundColor|color|borderColor|outlineColor|fill|stroke)$/.test(p)))).map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
    out = page(
        tmp_path,
        url,
        setup(
            p,
            stub("/api/app/chat-import", {}),
            stub("/api/whats_new/seen", {}),
            stub("/api/browse/import", {"job": True}),
            stub("/api/app/hotkey", HOTKEY),
        ),
        [
            until("!!document.querySelector('#whats-new')"),
            click("#whats-new .dsheet-foot .k-btn[data-variant=primary]"),
            wait(500),
            none,
            click("#computer .st-head button"),
            wait(500),
            none,
            click("#chat-import [role=switch]"),
            wait(500),
            none,
            click(GO_BACK),
            until(DIALOG_OPEN),
            none,
            key("Escape", "Escape", 27),
            wait(500),
            none,
            click("#connects .st-foldtrigger"),
            wait(500),
            none,
            click("#row-history .kr-acts button:nth-child(1)"),
            wait(500),
            none,
        ],
        reduced=True,
    )
    clean(out)
    lists = [v for v in out["v"] if isinstance(v, list)]
    assert lists and all(v == [] for v in lists), lists


# ---- the source: text only, the plainest kit, one settings row ----

SOURCES = [
    SRC / "settings" / "ui.tsx",
    SRC / "kit" / "Row.tsx",
    SRC / "lastaction.tsx",
    *sorted((SRC / "screens").glob("*.tsx")),
]


def test_the_status_sources_have_no_html_sinks_no_middle_dots_no_arrows_and_no_second_fetch():
    for f in SOURCES:
        t = f.read_text(encoding="utf-8")
        for bad in (
            "innerHTML",
            "dangerouslySetInnerHTML",
            "eval(",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "fetch(",
            "<style",
            "N/A",
        ):
            assert bad not in t, (f.name, bad)
        for ch in ("·", "→", "↻", "◐"):
            assert ch not in t, (f.name, repr(ch))
        assert "transition: none" not in t and 'style="' not in t


def test_the_settings_row_is_documented_at_the_top_of_its_file_and_is_the_only_row_the_status_screens_use():
    t = (SRC / "kit" / "Row.tsx").read_text(encoding="utf-8")
    assert t.startswith("/* Row:") and "Props" in t.split("*/")[0]
    for prop in ("label", "detail", "value", "time", "state", "actions", "check", "id"):
        assert re.search(rf"^\s+{prop}\s", t.split("*/")[0], re.MULTILINE), prop
    for f in (
        SRC / "screens" / n
        for n in ("status.tsx", "updates.tsx", "news.tsx", "vault.tsx", "llm.tsx")
    ):
        assert "<Row " not in f.read_text(encoding="utf-8"), (
            f.name
        )  # Board's plain Row is for boards with no settings


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3bstat-shots), light and dark at 1440 and 320 px ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "state", ["everything", "first-run", "empty", "hotkey-taken", "uninstall-app"]
)
def test_screenshots_of_the_status_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p, extra = STATES[state]
    hotkey = dict(extra).pop("hotkey", HOTKEY)
    routes = {k: v for k, v in extra.items() if k != "hotkey"}
    steps = [wait(500)]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 2200), (320, 4200)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"status-{state}-{scheme}-{w}.png")},
            ]
    out = page(tmp_path, url, setup(p, hotkey=hotkey, **routes), steps)
    clean(out)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_of_the_status_overlays(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = payload(rows=[ROW_STALE, ROW_BAD], update={**UPDATE, "mode": "app", "previous": "0.6.3"})
    steps = []
    for scheme in ("light", "dark"):
        m = {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]}
        steps += [
            m,
            {"op": "viewport", "w": 1440, "h": 900},
            click(GO_BACK),
            until(DIALOG_OPEN),
            {"op": "shot", "path": str(SHOTS / f"go-back-dialog-{scheme}-1440.png")},
            key("Escape", "Escape", 27),
            wait(400),
            {"op": "viewport", "w": 320, "h": 700},
            click(GO_BACK),
            until(DIALOG_OPEN),
            {"op": "shot", "path": str(SHOTS / f"go-back-dialog-{scheme}-320.png")},
            key("Escape", "Escape", 27),
            wait(400),
        ]
    out = page(tmp_path, url, setup(p), steps)
    clean(out)


# ---- Help (the Vault & Settings home): the commands table keeps an escaped pipe and every cell is text ----

HELP_MD = "Read this first.\n| Command | What it does |\n|---|---|\n| `/keepfold review` | Review what is due |\n| `/keepfold log assessment\\|result` | Records a result |\n| `plain` | Not a command |\n"


HELP_WORDS = "| Term | Meaning |\n|---|---|\n| **Fold** | A saved page <img src=x onerror=window.__pwn=1> [[notes/series]] |\n"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_help_shows_a_cell_with_an_escaped_pipe_as_one_pipe_and_every_cell_as_text(tmp_path, url):
    """Ported from the old Help tab: `a\\|b` in a commands cell is one cell holding `a|b`; the glossary's markup is text."""
    home = {"help": {"commands_md": HELP_MD, "glossary_md": HELP_WORDS}}
    out = run_page(
        tmp_path,
        url + "#settings",
        [
            READY,
            ev("window.__stub['/api/home'] = " + json.dumps(home) + "; 0"),
            click("#settings-help .st-foldtrigger"),
            until("!!document.querySelector('#settings-help dt code')", 6000),
            ev(
                "[...document.querySelectorAll('#settings-help dt code')].map((c) => c.textContent)"
            ),
            ev("[...document.querySelectorAll('#settings-help dd')].map((d) => d.textContent)"),
            ev(
                "[document.querySelectorAll('#settings-help img, #settings-help script, #settings-help a').length, typeof window.__pwn]"
            ),
        ],
        init=[STUB],
    )
    clean(out)
    cmds, texts, bad = out["vals"][-3:]
    assert cmds == [
        "/keepfold review",
        "/keepfold log assessment|result",
    ]  # the plain row is no command
    assert texts == [
        "Review what is due",
        "Records a result",
        "A saved page <img src=x onerror=window.__pwn=1> [[notes/series]]",
    ]
    assert bad == [0, "undefined"]


# ---- needs-action first, the working checks folded; Appearance and sound; the settings index ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_rows_that_need_you_come_first_and_the_working_checks_fold_under_one_line(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(payload(rows=[ROW_VAULT, ROW_STALE, ROW_OFF, ROW_BAD])),
        [
            ev("[...document.querySelectorAll('#computer > .kr-row')].map((r) => r.id)"),
            ev(
                "(() => { const f = document.querySelector('#computer .st-fine'); const t = f.querySelector('.st-more'); return [t.textContent, t.getAttribute('aria-expanded'), [...f.querySelectorAll('.kr-row')].map((r) => r.id), f.querySelector('.kr-row').offsetParent === null]; })()"
            ),
            click("#computer .st-fine .st-more"),
            wait(300),
            ev("document.querySelector('#row-vault').offsetParent !== null"),
        ],
    )
    clean(out)
    todo, fine, opened = out["v"]
    assert todo == ["row-history", "row-config"]  # the two that need you, in their own order
    assert fine == ["2 checks are working", "false", ["row-vault", "row-llm"], True]
    assert opened is True


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_appearance_and_sound_holds_the_look_the_brain_sound_and_language_with_the_capture_key_in_four_panels(
    tmp_path, url
):
    out = apage(
        tmp_path,
        url,
        setup(payload(), stub("/api/appearance", {})),
        [
            ev(
                "[...document.querySelectorAll('.st-panel')].map((p) => [p.id, [...p.querySelectorAll('.kr-row')].map((r) => r.id)])"
            ),
            ev("document.querySelector('main h1').textContent"),
            ev("document.querySelectorAll('.st-panel').length"),
        ],
    )
    clean(out)
    rows, h1, panels = out["v"]
    assert rows == [
        [
            "appearance",
            [
                "row-theme",
                "row-sky",
                "row-city",
                "row-accent",
                "row-size",
                "row-density",
                "row-corners",
                "row-glass",
                "row-motion",
                "row-fidget",
            ],
        ],
        ["brain-look", ["row-ground", "row-shape", "row-tone", "row-labels", "row-sites"]],
        ["sound-panel", ["row-sound", "row-volume", "row-events"]],
        ["language-panel", ["language-field", "hotkey-field"]],
    ]
    assert h1 == "Appearance & sound" and panels == 4


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_settings_index_links_appearance_has_no_group_of_one_and_reserves_one_line_per_row(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + "#settings",
        [
            READY,
            until("!!document.querySelector('.sh-group')", 8000),
            ev(
                "[...document.querySelectorAll('.sh-group:not(.sh-me)')].map((g) => [g.querySelectorAll('li').length, [...g.querySelectorAll('li a')].map((a) => a.dataset.page)])"
            ),
            ev(
                "(() => { const l = document.querySelector('.sh-line'); const fs = parseFloat(getComputedStyle(l).fontSize); return l.offsetHeight >= fs * 1.3 && l.offsetHeight < 2 * fs * 1.3; })()"
            ),
            ev("!!document.querySelector('.sh-me .k-seg')"),
        ],
        init=[STUB],
    )
    clean(out)
    groups, reserved, theme_here = out["vals"][-3:]
    assert all(n >= 2 for n, _ in groups), groups  # no group of one row
    assert any("appearance" in ids for _, ids in groups)
    assert reserved is True and theme_here is False


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_of_appearance_and_status_desktop(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)

    def shoot(scheme, name):
        return [
            {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
            {"op": "viewport", "w": 1440, "h": 1000},
            wait(500),
            {"op": "shot", "path": str(SHOTS / name)},
        ]

    p = payload(rows=[ROW_VAULT, ROW_STALE, ROW_OFF, ROW_BAD])
    clean(
        apage(
            tmp_path,
            url,
            setup(p, stub("/api/appearance", {})),
            shoot("light", "appearance-light-1440.png"),
        )
    )
    clean(page(tmp_path, url, setup(p), shoot("dark", "status-dark-1440.png")))
