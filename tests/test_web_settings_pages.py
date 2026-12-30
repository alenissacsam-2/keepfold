# ruff: noqa: E501, F811
"""Setup, Connect, Local model and Browsing pages. Tests what they add (the circulation ledger, the
paste card and its first-call line, Setup's first call and the one sentence about what can leave, Browsing's import lifecycle, the
skeletons) in a real headless Chrome or Edge under the app's CSP, and takes the screenshots (KEEPFOLD_SHOTS=<folder>: phone 390 x 844
at 3x, light and dark, and one desktop 1440 x 900). The old tests of the four screens stay in test_web_setup_*.py, test_web_connect_*.py,
test_web_browse_*.py and test_web_egress_*.py. Same driver and helpers as _web_shell_helpers.py."""

import copy
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _web_browse_helpers import CHROME, COMET, HISTORY, view
from _web_browse_helpers import page as bpage
from _web_browse_helpers import setup as bsetup
from _web_connect_helpers import connect_payload, cpage, tgt
from _web_egress_helpers import clean
from _web_egress_helpers import page as epage
from _web_egress_helpers import setup as esetup
from _web_setup_helpers import base, setup_init, variant  # noqa: F401  (base is a fixture)
from _web_setup_helpers import page as spage
from _web_shell_helpers import (  # noqa: F401  (url and live are fixtures)
    click,
    ev,
    live,
    until,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import fnstub, stub
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)

pytestmark = pytest.mark.usefixtures("home", "fakes")
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/settings-pages-shots"))


def stamp(**ago) -> str:
    return (datetime.now(UTC) - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def call(ts: str, n: int) -> dict:
    return {
        "ts": ts,
        "tool": "keepfold_prime",
        "chars": 200,
        "trimmed": [],
        "served": [
            {
                "block": "core",
                "items": [{"id": f"p{i}", "kind": "page", "title": f"Page {i}"} for i in range(n)],
            }
        ],
    }


def xray(*clients) -> dict:
    return {
        "clients": [
            {
                "client": c,
                "name": c,
                "total": len(k),
                "scopes": ["all"],
                "rule": None,
                "shared": [],
                "often": [],
                "wide": None,
                "calls": k,
            }
            for c, k in clients
        ],
        "pinned": [],
        "muted": [],
        "profiles": {"profiles": [], "unknown": []},
        "profiles_max": 8,
        "all_scopes": ["all"],
    }


APPS = [
    tgt("claude-desktop", "Claude Desktop", connected=True),
    tgt("cursor", "Cursor", connected=True),
    tgt("hermes", "Hermes"),
]
LEDGER = xray(
    ("Claude Desktop", [call(stamp(hours=2), 3), call(stamp(days=2), 2), call(stamp(days=30), 9)])
)


# ---- Connect: Borrowed this week ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_ledger_lists_each_app_its_last_call_and_the_cards_it_borrowed_this_week(tmp_path, url):
    probe = """(() => { const c = document.querySelector('#connect-ledger'); return {
      title: c.querySelector('h2').textContent, note: c.querySelector('.st-note').textContent, notch: c.classList.contains('icard-notch'),
      rows: [...c.querySelectorAll('tbody tr')].map((r) => ({ name: r.querySelector('.cn-ln').textContent, state: r.querySelector('.cn-st').textContent, cells: [...r.querySelectorAll('td')].map((d) => d.textContent.trim()), btn: (r.querySelector('button') || {}).ariaLabel || null })),
      total: c.querySelector('tfoot').textContent, first: document.querySelector('#connect-ledger h2').textContent }; })()"""
    out = cpage(
        tmp_path,
        url,
        connect_payload(targets=APPS),
        [until("!document.querySelector('#connect-ledger .cn-sk')"), ev(probe)],
        stub("/api/xray", LEDGER),
    )
    clean(out)
    v = out["v"][-1]
    assert (
        v["title"] == "Borrowed this week"
        and v["first"] == "Borrowed this week"
        and " to " in v["note"]
    )
    assert [r["name"] for r in v["rows"]] == ["Claude Desktop", "Cursor", "Hermes"]
    assert [r["state"] for r in v["rows"]] == ["Connected", "Connected", "Not connected"]
    claude, cursor, hermes = v["rows"]
    assert (
        claude["cells"][1] == "5" and claude["cells"][0] != "Not yet"
    )  # the 30-day-old call is out of the week
    assert cursor["cells"] == ["Not yet", "0"]
    assert hermes["btn"] == "Connect Hermes" and hermes["cells"] == ["Connect"]
    assert v["total"] == "Lent this week5"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_ledger_with_no_app_found_says_where_to_get_one_in_the_same_sentence(tmp_path, url):
    out = cpage(
        tmp_path,
        url,
        connect_payload(targets=[tgt("zed", "Zed", detected=False)]),
        [
            until("!!document.querySelector('#connect-ledger')"),
            ev(
                "[document.querySelector('#connect-ledger').textContent, document.querySelector('#connect-ledger a').textContent]"
            ),
        ],
        stub("/api/xray", xray()),
    )
    clean(out)
    assert (
        out["v"][-1][1] == "Get Claude Desktop"
        and "No AI app was found on this computer. Get Claude Desktop, or paste Keepfold into an agent below."
        in out["v"][-1][0]
    )


# ---- Connect: Paste this into your agent ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_paste_card_copies_then_waits_then_says_the_first_call_with_one_dot(tmp_path, url):
    later = (
        "window.__stub['/api/xray'] = "
        + json.dumps(xray(("Hermes", [call("2999-01-01T00:00:00Z", 2)])))
        + "; 0"
    )
    out = cpage(
        tmp_path,
        url,
        connect_payload(targets=APPS),
        [
            ev("document.querySelector('#connect-paste [role=status]').textContent"),
            click("#connect-paste .cn-paste .k-btn"),
            wait(300),
            ev(
                "[window.__copied, document.querySelector('#connect-paste [role=status]').textContent, document.querySelectorAll('#s-connect .st-dot').length]"
            ),
            ev(later),
            until("document.querySelectorAll('#connect-paste .st-dot').length === 1", 9000),
            ev(
                "[document.querySelector('#connect-paste [role=status]').textContent, document.querySelectorAll('#s-connect .st-dot').length]"
            ),
        ],
        stub("/api/xray", xray()),
    )
    clean(out)
    quiet, waiting, done = out["v"][0], out["v"][1], out["v"][-1]
    assert quiet == ""
    assert (
        waiting[0] == ["Use Keepfold at the start of every chat."]
        and waiting[1].startswith("Waiting for your agent")
        and waiting[2] == 0
    )
    assert (
        done[0].startswith("Hermes connected. Hermes asked Keepfold at ")
        and done[0].endswith("and got 2 lines.")
        and done[1] == 1
    )


# ---- Setup: the first call and the one sentence ----


def two_apps(v, on):
    v = copy.deepcopy(v)
    v["vault"]["done"] = v["embed"]["done"] = True
    v["connect"] = [
        {"id": "claude-desktop", "label": "Claude Desktop", "detected": True, "connected": on}
    ]
    return v


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_says_what_can_leave_links_the_xray_and_asks_for_the_first_call(tmp_path, url, base):
    probe = "[document.querySelector('.setup-egress').textContent, document.querySelector('.setup-egress a').getAttribute('href'), document.querySelector('#first-call').textContent]"
    out = spage(
        tmp_path, url, setup_init(two_apps(base, False), stub("/api/xray", xray())), [ev(probe)]
    )
    clean(out)
    sentence, href, card = out["v"][-1]
    assert (
        sentence.startswith(
            "Only the lines an AI app you connect asks for, and anything you switch on yourself, leave this computer."
        )
        and href == "#xray"
    )
    assert card.startswith("Your first call") and "Go to Connect AI apps" in card


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_waits_for_the_connected_apps_first_call_and_shows_it_when_it_lands(
    tmp_path, url, base
):
    later = (
        "window.__stub['/api/xray'] = "
        + json.dumps(xray(("Claude Desktop", [call(stamp(seconds=-900), 4)])))
        + "; 0"
    )
    out = spage(
        tmp_path,
        url,
        setup_init(two_apps(base, True), stub("/api/xray", xray())),
        [
            ev("document.querySelector('#first-call').textContent"),
            ev(later),
            until("document.querySelectorAll('#first-call .st-dot').length === 1", 9000),
            ev(
                "[document.querySelector('#first-call').textContent, document.querySelectorAll('.st-dot').length]"
            ),
        ],
    )
    clean(out)
    waiting, landed = out["v"][0], out["v"][-1]
    assert "Waiting for Claude Desktop to call Keepfold." in waiting
    assert (
        "Claude Desktop asked Keepfold at " in landed[0]
        and "and got 4 lines." in landed[0]
        and "Show what Claude Desktop got" in landed[0]
        and landed[1] == 1
    )


# ---- Browsing: the import's life ----

RUNNING = {
    "name": "Importing past history",
    "section": "browse",
    "running": True,
    "cancellable": True,
    "line": "",
    "seconds": 3,
    "error": None,
    "result": None,
    "progress": {"step": 2, "steps": 5, "label": "saving new visits", "pct": 40, "overall": 30},
}
ENDED = {
    **RUNNING,
    "running": False,
    "cancellable": False,
    "progress": None,
    "result": {"ok": True},
}


LIFE = "document.querySelector('#b-life').textContent"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_import_status_card_goes_from_first_use_to_a_last_import_date(tmp_path, url):
    first = bpage(
        tmp_path,
        url,
        bsetup(view(history={**HISTORY, "imported": None})),
        [
            ev(
                "[document.querySelector('#b-status h2').textContent, document.querySelector('#b-life').textContent, document.querySelector('#b-life .k-btn[data-variant=primary]').textContent, document.querySelector('main section.st-panel h2').textContent]"
            )
        ],
    )
    clean(first)
    assert first["v"][-1][0] == "Import status" and first["v"][-1][3] == "Import status"
    assert (
        first["v"][-1][1].startswith(
            "Not yetNothing imported yetImport my past history and its progress shows here"
        )
        and first["v"][-1][2] == "Import my past history"
    )
    last = bpage(tmp_path, url, bsetup(), [ev(LIFE)])
    clean(last)
    assert last["v"][-1].startswith(
        "DoneLast importNew visits come in on their own while Keepfold runs.2026-12-10T08:00:00Z"
    )
    none = bpage(
        tmp_path,
        url,
        bsetup(
            view(history={"available": True, "imported": None, "scanned": False, "sources": []})
        ),
        [
            ev(
                "[document.querySelector('#b-life').textContent, document.querySelectorAll('#b-life button').length]"
            )
        ],
    )
    clean(none)
    assert (
        none["v"][-1][1] == 0
        and "Once a browser is found on this computer, import its history" in none["v"][-1][0]
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_running_import_is_forming_with_its_step_and_a_queued_one_waits(tmp_path, url):
    running = bpage(
        tmp_path,
        url,
        bsetup(view(), None, **{"/api/job": {"job": RUNNING}}),
        [
            until("document.querySelector('#b-life').textContent.includes('Forming')", 6000),
            ev(LIFE),
        ],
    )
    clean(running)
    assert running["v"][-1].endswith(
        "Importing past historyStep 2 of 5: saving new visits. 40% of this step."
    )
    queued = {**RUNNING, "progress": None, "line": ""}
    wait_ = bpage(
        tmp_path,
        url,
        bsetup(view(), None, **{"/api/job": {"job": queued}}),
        [until("document.querySelector('#b-life').textContent.includes('Queued')", 6000), ev(LIFE)],
    )
    clean(wait_)
    assert wait_["v"][-1].endswith("Waiting to start. It begins in a moment.")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    ("result", "error", "word", "sentence", "button"),
    [
        (
            {"ok": True, "counts": {"days_written": 12, "local_model_used": False}},
            None,
            "Searchable now",
            "12 day pages are in search now. Their summaries form later, when the local model is idle.",
            None,
        ),
        (
            {"ok": True, "counts": {"days_written": 0}},
            None,
            "Done",
            "Nothing new since the last import.",
            None,
        ),
        (
            {"ok": False, "need": "embed", "lines": ["x"]},
            None,
            "Delayed",
            "It needs the search model first. Download it and run the import again.",
            "Download the search model",
        ),
        (
            {"ok": False, "cancelled": True},
            None,
            "Delayed",
            "Stopped. What was read is saved, and the next import goes on from there.",
            "Try again",
        ),
        (
            None,
            "ValueError",
            "Failed",
            "It did not finish. What was already saved is safe; try it again.",
            "Try again",
        ),
    ],
)
def test_an_ended_import_says_its_state_in_one_chip_and_one_sentence_with_a_one_tap_fix(
    tmp_path, url, result, error, word, sentence, button
):
    ended = {**ENDED, "result": result, "error": error}
    answers = fnstub(
        "/api/job",
        f"(() => {{ let n = 0; return () => ({{job: ++n < 2 ? {json.dumps(RUNNING)} : {json.dumps(ended)}}}); }})()",
    )
    out = bpage(
        tmp_path,
        url,
        bsetup(view(), None, answers),
        [
            until(
                f"document.querySelector('#b-life').textContent.startsWith({json.dumps(word)})",
                9000,
            ),
            ev(
                "[document.querySelector('#b-life .k-state').textContent, document.querySelector('#b-life .kr-detail').textContent, [...document.querySelectorAll('#b-life .kr-acts button')].map((b) => b.textContent)]"
            ),
        ],
    )
    assert (
        out["v"][-1][0] == word
        and out["v"][-1][1] == sentence
        and out["v"][-1][2] == ([button] if button else [])
    )


# ---- skeletons: the final layout's cards, drawn while the first answer is on its way ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    ("hash_", "count"), [("setup", 3), ("connect", 3), ("llm", 3), ("browse", 3)]
)
def test_each_screen_loads_as_cards_shaped_like_its_final_layout(tmp_path, url, hash_, count):
    from _web_shell_helpers import READY, STUB, run_page

    slow = (
        "window.__stub['/api/" + hash_ + "'] = () => new Promise(() => {}); 0"
    )  # an answer that never comes
    # the four settings pages draw the settings skeleton (three panels of rows); the review and wrap-up pages keep the card skeleton
    SK = (
        (".st-skel .st-panel", ".k-bone", ".st-skel .st-panel")
        if hash_ in ("setup", "connect", "llm", "browse")
        else (".sk-card", ".sk-bar", ".icard-notch")
    )
    out = run_page(
        tmp_path,
        url + "#" + hash_,
        [
            READY,
            until(  # the skeleton is drawn (it can lag the first paint on a loaded runner)
                "!!document.querySelector('#s-" + hash_ + " .body " + SK[0] + "')"
            ),
            wait(600),
            ev(
                "(() => { const b = document.querySelector('#s-"
                + hash_
                + " .body'); return [b.getAttribute('data-state'), b.querySelectorAll('"
                + SK[0]
                + "').length, b.querySelectorAll('"
                + SK[1]
                + "').length > 6, b.querySelectorAll('"
                + SK[2]
                + "').length, !!document.querySelector('.sheet.ph')]; })()"
            ),
        ],
        init=[
            STUB,
            stub(
                "/api/status",
                {
                    "rows": [],
                    "first_run": False,
                    "vault": "D:\\Notes",
                    "update": None,
                    "whats_new": {"show": [], "current": None},
                    "chat_import": True,
                    "land": hash_,
                },
            ),
            stub("/api/job", {"job": None}),
            slow,
        ],
        limit=150,
    )
    assert out["vals"][-1] == ["loading", count, True, count, False]


# ---- screenshots ----

SIZES = ((390, 844, 3), (1440, 900, 1))


def shoot(name, make, *, tall=2600):
    """`make(steps, dpr)` runs the page with those steps: phone light and dark, desktop light and dark, then one tall phone shot of the whole screen."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    for w, h, dpr in SIZES:
        steps = []
        for scheme in ("light", "dark"):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(700),
                {"op": "shot", "path": str(SHOTS / f"{name}-{scheme}-{w}.png")},
            ]
        if w == 390:
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "light"}]},
                {"op": "viewport", "w": w, "h": tall},
                wait(700),
                {"op": "shot", "path": str(SHOTS / f"{name}-light-{w}-full.png")},
            ]
        make(steps, dpr)


SHOT = pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_connect(tmp_path, url):
    payload = connect_payload(
        targets=[
            tgt("claude-desktop", "Claude Desktop", connected=True),
            tgt("cursor", "Cursor", connected=True),
            tgt("chatgpt", "ChatGPT", connected=True),
            tgt("hermes", "Hermes"),
        ]
    )
    led = xray(
        ("Claude Desktop", [call(stamp(hours=3), 14), call(stamp(days=1), 9)]),
        ("Cursor", [call(stamp(days=2), 11)]),
        ("ChatGPT", [call(stamp(days=3), 6)]),
    )
    shoot(
        "connect",
        lambda steps, dpr: clean(
            cpage(
                tmp_path,
                url,
                payload,
                [until("!document.querySelector('#connect-ledger .cn-sk')"), *steps],
                stub("/api/xray", led),
                dpr=dpr,
            )
        ),
        tall=3600,
    )


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_setup(tmp_path, url, base):
    v = two_apps(base, True)
    v["connect"] += [{"id": "cursor", "label": "Cursor", "detected": True, "connected": False}]
    led = xray(("Claude Desktop", [call(stamp(minutes=1), 5)]))
    shoot(
        "setup",
        lambda steps, dpr: clean(
            spage(
                tmp_path,
                url,
                setup_init(v, stub("/api/xray", led)),
                [until("!!document.querySelector('#first-call .st-dot')", 9000), *steps],
                dpr=dpr,
            )
        ),
        tall=3400,
    )


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_llm(tmp_path, url):
    line = "pulling 6a0746a1ec1a:  47% ▕██████            ▏ 1.4 GB/3.0 GB  7.2 MB/s    3m50s"
    job = {
        "name": "Downloading qwen3.5:4b",
        "section": "llm",
        "running": True,
        "cancellable": True,
        "line": line,
        "seconds": 20,
        "error": None,
        "result": None,
        "progress": None,
    }
    p = llm_payload(
        model="qwen3.5:2b", enabled=True, ollama=["qwen3.5:2b"], models=[], ollama_state="running"
    )
    init = esetup(
        None, stub("/api/llm", p), stub("/api/llm/settings", {}), stub("/api/job", {"job": job})
    )
    shoot(
        "llm",
        lambda steps, dpr: clean(
            epage(
                tmp_path,
                url,
                init,
                [until("!!document.querySelector('.lm-pull')", 8000), *steps],
                hash_="#llm",
                ready="!!document.querySelector('#llm-model')",
                dpr=dpr,
            )
        ),
        tall=3000,
    )


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_browse(tmp_path, url):
    v = view(
        history={**HISTORY, "sources": [CHROME, COMET]},
        settings={**view()["settings"], "deny": ["mail.example.com", "netbanking.example.com"]},
    )
    shoot(
        "browse",
        lambda steps, dpr: clean(
            bpage(
                tmp_path,
                url,
                bsetup(v, None, **{"/api/job": {"job": RUNNING}}),
                [
                    until(
                        "document.querySelector('#b-life').textContent.includes('Forming')", 6000
                    ),
                    *steps,
                ],
                dpr=dpr,
            )
        ),
        tall=4200,
    )


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_EVAL"), reason="debug only")
def test_debug_connect_overflow(tmp_path, url):
    steps = [
        {"op": "viewport", "w": int(os.environ.get("KEEPFOLD_W", 390)), "h": 844},
        wait(500),
        *[ev(j) for j in os.environ["KEEPFOLD_EVAL"].split(";;")],
    ]
    out = cpage(
        tmp_path,
        url,
        connect_payload(targets=APPS),
        [until("!document.querySelector('#connect-ledger .cn-sk')"), *steps],
        stub("/api/xray", LEDGER),
    )
    print("RESULT", json.dumps(out["v"][1:], indent=1))


# ---- the welcome guide as the mockup ----

from _web_egress_helpers import llm_payload  # noqa: E402
from _web_setup_helpers import NEXT, wg_page, wg_variant  # noqa: E402


def apps3(v):
    v = copy.deepcopy(v)
    v["connect"] = [
        {"id": i, "label": n, "detected": True, "connected": False}
        for i, n in (
            ("claude-desktop", "Claude Desktop"),
            ("cursor", "Cursor"),
            ("hermes", "Hermes"),
        )
    ]
    return v


GUIDE2 = """(() => { const q = (s) => document.querySelector(s); return {
  card: q('#wg-body .wg-found h3').textContent, note: q('#wg-body .wg-found .st-note').textContent, rows: [...document.querySelectorAll('#wg-body .wg-found .kr-label')].map((l) => l.textContent),
  details: [...document.querySelectorAll('#wg-body .wg-found .kr-detail')].map((l) => l.textContent), later: q('.wg-later').textContent, connect: q('#wg-connect').textContent,
  inFoot: !!q('.dsheet-foot #wg-connect'), restart: (q('.wg-restart') || {}).textContent || null, title: q('#wg-title').textContent, mascotInTitle: !!q('#wg-title .mascot'),
  titleSize: getComputedStyle(q('#wg-title')).fontSize, bar: q('#wg-bar').getAttribute('role'), skip: q('#wg-skip').textContent }; })()"""


# the connect screen is drawn and settled: every part GUIDE2 reads is there and no finite animation runs (a fixed wait missed it on a slow runner)
GUIDE2_READY = until_skip(
    "['#wg-body .wg-found h3', '#wg-body .wg-found .st-note', '.wg-later', '#wg-connect', '#wg-title', '#wg-bar', '#wg-skip'].every((s) => !!document.querySelector(s)) && "
    + "document.getAnimations().every((a) => a.playState !== 'running' || !a.effect || !isFinite(a.effect.getComputedTiming().endTime))",
    12000,
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_guides_connect_step_is_one_found_card_with_a_count_and_connect_follows_the_ticks(
    tmp_path, url, base
):
    p = apps3(wg_variant(base, vault=1))
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            GUIDE2_READY,
            ev(GUIDE2),
            click("#wg-cb-hermes [role=checkbox]"),
            wait(200),
            ev("document.querySelector('#wg-connect').textContent"),
        ],
        cfg={"width": 1100},
    )
    clean(out)
    v = out["v"][-2]
    assert (
        v["card"] == "Found on this computer"
        and v["note"] == "3 apps"
        and v["rows"] == ["Claude Desktop", "Cursor", "Hermes"]
    )
    assert v["details"] == ["Found on this computer; not connected."] * 3
    assert (
        v["later"]
        == "Use ChatGPT or Gemini in a browser? You can paste a short card about you into them later, from Connect."
    )
    assert (
        v["connect"] == "Connect and continue" and v["inFoot"] is True and v["restart"] is None
    )  # the footer primary on a wide screen too (wave B); the restart note stays out of it
    assert (
        v["title"] == "Connect your AI apps"
        and v["mascotInTitle"] is True
        and v["titleSize"] == "34px"
        and v["bar"] == "progressbar"
        and v["skip"] == "Skip for now"
    )
    assert out["v"][-1] == "Connect and continue"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_on_a_phone_the_restart_note_and_connect_are_pinned_in_the_foot(tmp_path, url, base):
    p = apps3(wg_variant(base, vault=1))
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            GUIDE2_READY,
            ev(GUIDE2),
            click("#wg-cb-hermes [role=checkbox]"),
            wait(200),
            ev(
                "[document.querySelector('#wg-connect').textContent, Math.round(document.querySelector('#wg-connect').getBoundingClientRect().width), Math.round(document.querySelector('.dsheet-foot').getBoundingClientRect().width)]"
            ),
        ],
        cfg={"width": 375},
    )
    clean(out)
    v = out["v"][-2]
    assert (
        v["inFoot"] is True
        and v["restart"] == "Each app restarts once so it can see Keepfold."
        and v["connect"] == "Connect and continue"
    )
    assert (
        out["v"][-1][0] == "Connect and continue" and out["v"][-1][1] >= out["v"][-1][2] - 40
    )  # full width


def STEP(n: str) -> dict:
    """Wait until the guide shows screen n (a fixed wait missed a click on a slow runner)."""
    return {
        "op": "until",
        "js": f"(document.querySelector('#welcome .wg-top .st-steptext') || {{}}).textContent === 'Step {n} of 4'",
        "ms": 12000,
        "skip": True,
    }


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    ("ts", "dot"), [("now", 1), ("2099-01-01T10:02:00Z", 0)], ids=["today", "later"]
)  # fixed ids: xdist workers collect at different seconds
def test_the_guides_last_step_shows_the_call_landing_with_the_dot_only_when_it_was_today(
    tmp_path, url, base, ts, dot
):
    # stamped at run time, 2 min ahead so it lands after step 4 opens (`since`); a collection-time stamp fell before it once the suite ran past 15 min (CI 49281639753)
    ts = stamp(seconds=-120) if ts == "now" else ts
    p = wg_variant(base, vault=1, connect=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            STEP("1"),
            NEXT,
            STEP("2"),
            NEXT,
            STEP("3"),
            NEXT,
            STEP("4"),
            until("!!document.querySelector('.wgp-ok')", 12000),
            ev(
                "[document.querySelectorAll('#wg-body .wgp-ok .st-dot').length, document.querySelectorAll('#wg-body .wgp-ok svg').length, document.querySelector('.wgp-ok').textContent]"
            ),
        ],
        hash_="#welcome",
        **{"/api/xray": xray(("X", [call(ts, 2)]))},
    )
    clean(out)
    n, glyph, text = out["v"][-1]
    assert (
        n == dot
        and glyph == (0 if dot else 1)
        and text.startswith("X asked Keepfold about you at ")
        and text.endswith("and got 2 lines.")
    )


# ---- Setup's first call: ink unless it was today ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_an_older_first_call_is_drawn_in_ink_with_its_day(tmp_path, url, base):
    out = spage(
        tmp_path,
        url,
        setup_init(
            two_apps(base, True),
            stub("/api/xray", xray(("Claude Desktop", [call(stamp(days=3), 5)]))),
        ),
        [
            until("!!document.querySelector('#first-call .fc-line')", 9000),
            ev(
                "[document.querySelectorAll('#first-call .st-dot').length, document.querySelector('#first-call .fc-line').textContent]"
            ),
        ],
    )
    clean(out)
    assert (
        out["v"][-1][0] == 0
        and out["v"][-1][1].startswith("Claude Desktop last asked Keepfold on ")
        and out["v"][-1][1].endswith("and got 5 lines.")
    )


# ---- Local model: the cards ----

LLM_CARDS = """(() => { const g = document.querySelector('#llm-model'); return {
  role: g.getAttribute('role'), name: g.getAttribute('aria-label'),
  cards: [...g.querySelectorAll('.lm-card')].map((c) => ({ name: c.querySelector('.lm-name').textContent, size: (c.querySelector('.callno') || {}).textContent || null, checked: c.querySelector('[role=radio]').getAttribute('aria-checked'),
    state: c.querySelector('.lm-state').textContent, acts: [...c.querySelectorAll('.lm-acts button')].map((b) => [b.textContent, b.disabled]) })),
  foot: document.querySelector('#llm-foot').textContent, runnersOpen: document.querySelector('#llm-runners-trigger').getAttribute('aria-expanded'), downloadLast: [...document.querySelectorAll('#s-llm .st-panel')].pop().id }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_installed_model_is_a_radio_card_with_its_size_state_and_the_chosen_ones_actions(
    tmp_path, url
):
    p = llm_payload(model="qwen3.5:4b", enabled=True, ollama=["qwen3.5:4b", "qwen3.5:2b"])
    out = epage(
        tmp_path,
        url,
        esetup(
            None,
            stub("/api/llm", p),
            stub("/api/llm/settings", {}),
            stub("/api/llm/test", {"job": True}),
        ),
        [
            ev(LLM_CARDS),
            click("#llm-model .lm-card:nth-child(2) [role=radio]"),
            wait(300),
            ev(LLM_CARDS + ".cards.map((c) => [c.checked, c.acts.length])"),
            wait(400),
            ev("window.__posts"),
        ],
        hash_="#llm",
        ready="!!document.querySelector('#llm-model')",
    )
    clean(out)
    v = out["v"]
    assert v[0]["role"] == "radiogroup" and v[0]["name"] == "Model"
    four, two, lms = v[0]["cards"]
    assert (
        four["name"] == "qwen3.5:4b"
        and four["size"] == "about 3 GB"
        and four["checked"] == "true"
        and four["state"] == "Downloaded in OllamaIn use"
        and [a[0] for a in four["acts"]] == ["Load", "Test"]
        and four["acts"][0][1] is True
    )
    assert two["size"] == "about 2 GB" and two["checked"] == "false" and two["acts"] == []
    assert (
        lms["name"] == "qwen/qwen3.5-2b"
        and lms["size"] == "about 2 GB"
        and lms["state"] == "Downloaded in LM Studio"
    )
    assert (
        v[0]["foot"] == "Models run in Ollama, which is running."
        and v[0]["runnersOpen"] == "false"
        and v[0]["downloadLast"] == "llm-download"
    )
    assert v[1] == [["false", 0], ["true", 2], ["false", 0]]  # the actions move to the chosen card
    assert v[2] == [["/api/llm/settings", {"model": "qwen3.5:2b", "runner": "ollama"}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_pull_in_progress_shows_in_its_card_as_a_bar_with_its_words_and_cancel(tmp_path, url):
    line = "pulling 6a0746a1ec1a:  47% ▕██████            ▏ 1.4 GB/3.0 GB  7.2 MB/s    3m50s"
    job = {
        "name": "Downloading qwen3.5:9b",
        "section": "llm",
        "running": True,
        "cancellable": True,
        "line": line,
        "seconds": 20,
        "error": None,
        "result": None,
        "progress": None,
    }
    out = epage(
        tmp_path,
        url,
        esetup(None, stub("/api/llm", llm_payload()), stub("/api/job", {"job": job})),
        [
            until("!!document.querySelector('.lm-pull')", 8000),
            ev(
                "[document.querySelector('.lm-pull [role=progressbar]').getAttribute('aria-label'), document.querySelector('.lm-pull-t').textContent, document.querySelector('.lm-pull .k-btn').getAttribute('aria-label'), document.querySelector('.lm-pull').closest('.lm-card').querySelector('.lm-name').textContent, document.querySelector('.lm-pull [role=progressbar]').getAttribute('aria-valuenow')]"
            ),
        ],
        hash_="#llm",
        ready="!!document.querySelector('#llm-model')",
    )
    clean(out)
    assert out["v"][-1] == [
        "Downloading qwen3.5:9b",
        "1.4 of 3.0 GB, about 4 min leftCancel",
        "Cancel the download of qwen3.5:9b",
        "qwen3.5:9b",
        "47",
    ]


def guide_shots(tmp_path, url, p, shoot_steps, hash_="#setup", **routes):
    """Walk the welcome guide to its last step, shooting the steps named: phone 390 at 3x (light, dark, tall) then desktop 1440 (light, dark)."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    for dpr, w, h in ((3, 390, 844), (1, 1440, 900)):
        steps = [wait(1300)]
        for st in range(1, 5):
            if st > 1:
                steps += [NEXT, wait(900)]
            if st not in shoot_steps:
                continue
            for scheme in ("light", "dark"):
                steps += [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": scheme}],
                    },
                    {"op": "viewport", "w": w, "h": h},
                    wait(600),
                    {"op": "shot", "path": str(SHOTS / f"guide{st}-{scheme}-{w}.png")},
                ]
            if w == 390:
                steps += [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": "light"}],
                    },
                    {"op": "viewport", "w": w, "h": 1700},
                    wait(600),
                    {"op": "shot", "path": str(SHOTS / f"guide{st}-light-{w}-full.png")},
                    {"op": "viewport", "w": w, "h": h},
                ]
        clean(wg_page(tmp_path, url, p, steps, cfg={"dpr": dpr}, hash_=hash_, **routes))


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_guide_steps_one_to_three(tmp_path, url, base):
    guide_shots(tmp_path, url, apps3(wg_variant(base, vault=1)), {1, 2, 3})


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_guide_last_step_with_the_call_landed(tmp_path, url, base):
    guide_shots(
        tmp_path,
        url,
        wg_variant(base, vault=1, connect=1),
        {4},
        hash_="#welcome",
        **{"/api/xray": xray(("X", [call(stamp(seconds=-40), 3)]))},
    )


# ---- one primary button on a page ----

PRIMARY = (
    "[...document.querySelectorAll('main .k-btn[data-variant=primary]')].map((b) => b.textContent)"
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_settings_page_leads_with_at_most_one_primary(tmp_path, url, base):
    """T1: Setup's one primary is the current step's (the connect step here; the later steps' buttons are not primary). Connect has none
    at rest (Apply leads only while a box differs; the ledger's Connect and Copy for your agent are not primary). Browsing has none at
    rest."""
    out = spage(
        tmp_path, url, setup_init(two_apps(base, False), stub("/api/xray", xray())), [ev(PRIMARY)]
    )
    clean(out)
    assert out["v"][-1] == ["Connect Claude Desktop"]
    out = cpage(
        tmp_path,
        url,
        connect_payload(targets=[tgt("claude-desktop", "Claude Desktop")]),
        [ev(PRIMARY)],
    )
    clean(out)
    assert out["v"][-1] == []
    out = bpage(tmp_path, url, bsetup(view(), None), [ev(PRIMARY)])
    clean(out)
    assert out["v"][-1] == []
