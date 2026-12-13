# ruff: noqa: E501, F811
"""R3c: Setup, Connect, Local model and Browsing in the card-catalogue look. Tests what R3c added (the circulation ledger, the
paste card and its first-call line, Setup's first call and the one sentence about what can leave, Browsing's import lifecycle, the
skeletons) in a real headless Chrome or Edge under the app's CSP, and takes the screenshots (KEEPFOLD_SHOTS=<folder>: phone 390 x 844
at 3x, light and dark, and one desktop 1440 x 900). The old tests of the four screens stay in test_web_setup, test_web_connect,
test_web_browse and test_web_egress. Same driver and helpers as test_web_shell.py."""

import copy
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_browse import CHROME, COMET, HISTORY, view
from test_web_browse import page as bpage
from test_web_browse import setup as bsetup
from test_web_connect import connect_payload, cpage, tgt
from test_web_egress import LLM_STATES, clean
from test_web_egress import page as epage
from test_web_egress import setup as esetup
from test_web_setup import base, setup_init, variant  # noqa: F401  (base is a fixture)
from test_web_setup import page as spage
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    click,
    ev,
    live,
    until,
    url,
    wait,
)
from test_web_status import fnstub, stub

pytestmark = pytest.mark.usefixtures("home", "fakes")
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/r3c-shots"))


def stamp(**ago) -> str:
    return (datetime.now(UTC) - timedelta(**ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def call(ts: str, n: int) -> dict:
    return {"ts": ts, "tool": "keepfold_prime", "chars": 200, "trimmed": [],
            "served": [{"block": "core", "items": [{"id": f"p{i}", "kind": "page", "title": f"Page {i}"} for i in range(n)]}]}


def xray(*clients) -> dict:
    return {"clients": [{"client": c, "name": c, "total": len(k), "scopes": ["all"], "rule": None, "shared": [], "often": [], "wide": None, "calls": k} for c, k in clients],
            "pinned": [], "muted": [], "profiles": {"profiles": [], "unknown": []}, "profiles_max": 8, "all_scopes": ["all"]}


APPS = [tgt("claude-desktop", "Claude Desktop", connected=True), tgt("cursor", "Cursor", connected=True), tgt("hermes", "Hermes")]
LEDGER = xray(("Claude Desktop", [call(stamp(hours=2), 3), call(stamp(days=2), 2), call(stamp(days=30), 9)]))


# ---- Connect: Borrowed this week ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_ledger_lists_each_app_its_last_call_and_the_cards_it_borrowed_this_week(tmp_path, url):
    probe = """(() => { const c = document.querySelector('#connect-ledger'); return {
      title: c.querySelector('h2').textContent, note: c.querySelector('.board-note').textContent, notch: c.classList.contains('icard-notch'),
      rows: [...c.querySelectorAll('tbody tr')].map((r) => ({ name: r.querySelector('.cn-ln').textContent, state: r.querySelector('.cn-st').textContent, cells: [...r.querySelectorAll('td')].map((d) => d.textContent.trim()), btn: (r.querySelector('button') || {}).ariaLabel || null })),
      total: c.querySelector('tfoot').textContent, first: document.querySelector('main section.board h2').textContent }; })()"""
    out = cpage(tmp_path, url, connect_payload(targets=APPS), [until("!document.querySelector('#connect-ledger .cn-sk')"), ev(probe)], stub("/api/xray", LEDGER))
    clean(out)
    v = out["v"][-1]
    assert v["title"] == "Borrowed this week" and v["first"] == "Borrowed this week" and v["notch"] is True and " to " in v["note"]
    assert [r["name"] for r in v["rows"]] == ["Claude Desktop", "Cursor", "Hermes"]
    assert [r["state"] for r in v["rows"]] == ["Connected", "Connected", "Not connected"]
    claude, cursor, hermes = v["rows"]
    assert claude["cells"][1] == "5" and claude["cells"][0] != "Not yet"  # the 30-day-old call is out of the week
    assert cursor["cells"] == ["Not yet", "0"]
    assert hermes["btn"] == "Connect Hermes" and hermes["cells"] == ["Connect"]
    assert v["total"] == "Lent this week5"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_ledger_with_no_app_found_says_where_to_get_one_in_the_same_sentence(tmp_path, url):
    out = cpage(tmp_path, url, connect_payload(targets=[tgt("zed", "Zed", detected=False)]), [until("!!document.querySelector('#connect-ledger')"), ev("[document.querySelector('#connect-ledger').textContent, document.querySelector('#connect-ledger a').textContent]")], stub("/api/xray", xray()))
    clean(out)
    assert out["v"][-1][1] == "Get Claude Desktop" and "No AI app was found on this computer. Get Claude Desktop, or paste Keepfold into an agent below." in out["v"][-1][0]


# ---- Connect: Paste this into your agent ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_paste_card_copies_then_waits_then_says_the_first_call_with_one_dot(tmp_path, url):
    later = "window.__stub['/api/xray'] = " + json.dumps(xray(("Hermes", [call("2999-01-01T00:00:00Z", 2)]))) + "; 0"
    out = cpage(tmp_path, url, connect_payload(targets=APPS), [
        ev("document.querySelector('#connect-paste [role=status]').textContent"),
        click("#connect-paste .btn-primary"), wait(300),
        ev("[window.__copied, document.querySelector('#connect-paste [role=status]').textContent, document.querySelectorAll('#s-connect .nt-dot').length]"),
        ev(later), until("document.querySelectorAll('#connect-paste .nt-dot').length === 1", 9000),
        ev("[document.querySelector('#connect-paste [role=status]').textContent, document.querySelectorAll('#s-connect .nt-dot').length]"),
    ], stub("/api/xray", xray()))
    clean(out)
    quiet, waiting, done = out["v"][0], out["v"][1], out["v"][-1]
    assert quiet == ""
    assert waiting[0] == ["Use Keepfold at the start of every chat."] and waiting[1].startswith("Waiting for your agent") and waiting[2] == 0
    assert done[0].startswith("Hermes connected. Hermes asked Keepfold at ") and done[0].endswith("and got 2 lines.") and done[1] == 1


# ---- Setup: the first call and the one sentence ----

def two_apps(v, on):
    v = copy.deepcopy(v)
    v["vault"]["done"] = v["embed"]["done"] = True
    v["connect"] = [{"id": "claude-desktop", "label": "Claude Desktop", "detected": True, "connected": on}]
    return v


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_says_what_can_leave_links_the_xray_and_asks_for_the_first_call(tmp_path, url, base):
    probe = "[document.querySelector('.setup-egress').textContent, document.querySelector('.setup-egress a').getAttribute('href'), document.querySelector('#first-call').textContent]"
    out = spage(tmp_path, url, setup_init(two_apps(base, False), stub("/api/xray", xray())), [ev(probe)])
    clean(out)
    sentence, href, card = out["v"][-1]
    assert sentence.startswith("Only the lines an AI app you connect asks for, and anything you switch on yourself, leave this computer.") and href == "#xray"
    assert card.startswith("Your first call") and "Go to Connect AI apps" in card


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_waits_for_the_connected_apps_first_call_and_shows_it_when_it_lands(tmp_path, url, base):
    later = "window.__stub['/api/xray'] = " + json.dumps(xray(("Claude Desktop", [call("2999-01-01T00:00:00Z", 4)]))) + "; 0"
    out = spage(tmp_path, url, setup_init(two_apps(base, True), stub("/api/xray", xray())), [
        ev("document.querySelector('#first-call').textContent"), ev(later),
        until("document.querySelectorAll('#first-call .nt-dot').length === 1", 9000), ev("[document.querySelector('#first-call').textContent, document.querySelectorAll('.nt-dot').length]"),
    ])
    clean(out)
    waiting, landed = out["v"][0], out["v"][-1]
    assert "Waiting for Claude Desktop to call Keepfold." in waiting
    assert "Claude Desktop asked Keepfold at " in landed[0] and "and got 4 lines." in landed[0] and "Show what Claude Desktop got" in landed[0] and landed[1] == 1


# ---- Browsing: the import's life ----

RUNNING = {"name": "Importing past history", "section": "browse", "running": True, "cancellable": True, "line": "", "seconds": 3, "error": None, "result": None,
           "progress": {"step": 2, "steps": 5, "label": "saving new visits", "pct": 40, "overall": 30}}
ENDED = {**RUNNING, "running": False, "cancellable": False, "progress": None, "result": {"ok": True}}


LIFE = "document.querySelector('#b-life').textContent"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_import_status_card_goes_from_first_use_to_a_last_import_date(tmp_path, url):
    first = bpage(tmp_path, url, bsetup(view(history={**HISTORY, "imported": None})), [ev("[document.querySelector('#b-status h2').textContent, document.querySelector('#b-life').textContent, document.querySelector('#b-life .btn-primary').textContent, document.querySelector('main section.board h2').textContent]")])
    clean(first)
    assert first["v"][-1][0] == "Import status" and first["v"][-1][3] == "Import status"
    assert first["v"][-1][1].startswith("Not yetNothing imported yetImport my past history and its progress shows here") and first["v"][-1][2] == "Import my past history"
    last = bpage(tmp_path, url, bsetup(), [ev(LIFE)])
    clean(last)
    assert last["v"][-1].startswith("DoneLast import2026-12-10T08:00:00Z")
    none = bpage(tmp_path, url, bsetup(view(history={"available": True, "imported": None, "scanned": False, "sources": []})), [ev("[document.querySelector('#b-life').textContent, document.querySelectorAll('#b-life button').length]")])
    clean(none)
    assert none["v"][-1][1] == 0 and "Once a browser is found on this computer, import its history" in none["v"][-1][0]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_running_import_is_forming_with_its_step_and_a_queued_one_waits(tmp_path, url):
    running = bpage(tmp_path, url, bsetup(view(), None, **{"/api/job": {"job": RUNNING}}), [until("document.querySelector('#b-life').textContent.includes('Forming')", 6000), ev(LIFE)])
    clean(running)
    assert running["v"][-1].endswith("Importing past historyStep 2 of 5: saving new visits. 40% of this step.")
    queued = {**RUNNING, "progress": None, "line": ""}
    wait_ = bpage(tmp_path, url, bsetup(view(), None, **{"/api/job": {"job": queued}}), [until("document.querySelector('#b-life').textContent.includes('Queued')", 6000), ev(LIFE)])
    clean(wait_)
    assert wait_["v"][-1].endswith("Waiting to start. It begins in a moment.")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(("result", "error", "word", "sentence", "button"), [
    ({"ok": True, "counts": {"days_written": 12, "local_model_used": False}}, None, "Searchable now", "12 day pages are in search now. Their summaries form later, when the local model is idle.", None),
    ({"ok": True, "counts": {"days_written": 0}}, None, "Done", "Nothing new since the last import.", None),
    ({"ok": False, "need": "embed", "lines": ["x"]}, None, "Delayed", "It needs the search model first. Download it and run the import again.", "Download the search model"),
    ({"ok": False, "cancelled": True}, None, "Delayed", "Stopped. What was read is saved, and the next import goes on from there.", "Try again"),
    (None, "ValueError", "Failed", "It did not finish. What was already saved is safe; try it again.", "Try again"),
])
def test_an_ended_import_says_its_state_in_one_chip_and_one_sentence_with_a_one_tap_fix(tmp_path, url, result, error, word, sentence, button):
    ended = {**ENDED, "result": result, "error": error}
    answers = fnstub("/api/job", f"(() => {{ let n = 0; return () => ({{job: ++n < 2 ? {json.dumps(RUNNING)} : {json.dumps(ended)}}}); }})()")
    out = bpage(tmp_path, url, bsetup(view(), None, answers), [until(f"document.querySelector('#b-life').textContent.startsWith({json.dumps(word)})", 9000), ev("[document.querySelector('#b-life .state').textContent, document.querySelector('#b-life .srow-detail').textContent, [...document.querySelectorAll('#b-life .srow-acts button')].map((b) => b.textContent)]")])
    assert out["v"][-1][0] == word and out["v"][-1][1] == sentence and out["v"][-1][2] == ([button] if button else [])


# ---- skeletons: the final layout's cards, drawn while the first answer is on its way ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(("hash_", "count"), [("setup", 3), ("connect", 3), ("llm", 3), ("browse", 3)])
def test_each_screen_loads_as_cards_shaped_like_its_final_layout(tmp_path, url, hash_, count):
    from test_web_shell import READY, STUB, run_page
    slow = "window.__stub['/api/" + hash_ + "'] = () => new Promise(() => {}); 0"  # an answer that never comes
    out = run_page(tmp_path, url + "#" + hash_, [READY, wait(600), ev("(() => { const b = document.querySelector('#s-" + hash_ + " .body'); return [b.getAttribute('data-state'), b.querySelectorAll('.sk-card').length, b.querySelectorAll('.sk-bar').length > 6, b.querySelectorAll('.icard-notch').length, !!document.querySelector('.sheet.ph')]; })()")],
                   init=[STUB, stub("/api/status", {"rows": [], "first_run": False, "vault": "D:\\Notes", "update": None, "whats_new": {"show": [], "current": None}, "chat_import": True, "land": hash_}), stub("/api/job", {"job": None}), slow], limit=150)
    assert out["vals"][-1] == ["loading", count, True, count, False]


# ---- screenshots ----

SIZES = ((390, 844, 3), (1440, 900, 1))


def shoot(name, make, *, tall=2600):
    """`make(steps, dpr)` runs the page with those steps: phone light and dark, desktop light and dark, then one tall phone shot of the whole screen."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    for w, h, dpr in SIZES:
        steps = []
        for scheme in ("light", "dark"):
            steps += [{"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]}, {"op": "viewport", "w": w, "h": h}, wait(700),
                      {"op": "shot", "path": str(SHOTS / f"{name}-{scheme}-{w}.png")}]
        if w == 390:
            steps += [{"op": "media", "features": [{"name": "prefers-color-scheme", "value": "light"}]}, {"op": "viewport", "w": w, "h": tall}, wait(700),
                      {"op": "shot", "path": str(SHOTS / f"{name}-light-{w}-full.png")}]
        make(steps, dpr)


SHOT = pytest.mark.skipif(not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots")


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_connect(tmp_path, url):
    payload = connect_payload(targets=[tgt("claude-desktop", "Claude Desktop", connected=True), tgt("cursor", "Cursor", connected=True), tgt("chatgpt", "ChatGPT", connected=True), tgt("hermes", "Hermes")])
    led = xray(("Claude Desktop", [call(stamp(hours=3), 14), call(stamp(days=1), 9)]), ("Cursor", [call(stamp(days=2), 11)]), ("ChatGPT", [call(stamp(days=3), 6)]))
    shoot("connect", lambda steps, dpr: clean(cpage(tmp_path, url, payload, [until("!document.querySelector('#connect-ledger .cn-sk')"), *steps], stub("/api/xray", led), dpr=dpr)), tall=3600)


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_setup(tmp_path, url, base):
    v = two_apps(base, True)
    v["connect"] += [{"id": "cursor", "label": "Cursor", "detected": True, "connected": False}]
    led = xray(("Claude Desktop", [call(stamp(minutes=1), 5)]))
    shoot("setup", lambda steps, dpr: clean(spage(tmp_path, url, setup_init(v, stub("/api/xray", led)), [until("!!document.querySelector('#first-call .nt-dot')", 9000), *steps], dpr=dpr)), tall=3400)


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_llm(tmp_path, url):
    init = esetup(None, stub("/api/llm", LLM_STATES["full"]), stub("/api/llm/settings", {}))
    shoot("llm", lambda steps, dpr: clean(epage(tmp_path, url, init, steps, hash_="#llm", ready="!!document.querySelector('#llm-runner, #s-llm .board')", dpr=dpr)), tall=3000)


@SHOT
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_browse(tmp_path, url):
    v = view(history={**HISTORY, "sources": [CHROME, COMET]}, settings={**view()["settings"], "deny": ["mail.example.com", "netbanking.example.com"]})
    shoot("browse", lambda steps, dpr: clean(bpage(tmp_path, url, bsetup(v, None, **{"/api/job": {"job": RUNNING}}), [until("document.querySelector('#b-life').textContent.includes('Forming')", 6000), *steps], dpr=dpr)), tall=4200)


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_EVAL"), reason="debug only")
def test_debug_connect_overflow(tmp_path, url):
    steps = [{"op": "viewport", "w": int(os.environ.get("KEEPFOLD_W", 390)), "h": 844}, wait(500), *[ev(j) for j in os.environ["KEEPFOLD_EVAL"].split(";;")]]
    out = cpage(tmp_path, url, connect_payload(targets=APPS), [until("!document.querySelector('#connect-ledger .cn-sk')"), *steps], stub("/api/xray", LEDGER))
    print("RESULT", json.dumps(out["v"][1:], indent=1))
