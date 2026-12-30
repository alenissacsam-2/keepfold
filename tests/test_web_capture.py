# ruff: noqa: E501, F811, UP031
"""Quick capture (web/capture.html + web/src/capture.ts, vanilla TypeScript) in a real headless
Chrome or Edge under the app's CSP, driven by tests/shell_driver.cjs. Ports test_app_js.py's
test_the_capture_box_says_what_enter_does_saves_and_hides and adds the new look: the eyes, the slip,
the torn-edge glyph, reduced motion, the first paint. Skipped without node 22+ or a Chromium browser."""

import json
import os
import re
from pathlib import Path

import pytest
from _web_shell_helpers import ANIMS_DONE, MOVING, ev, key, run_page, until, until_skip, wait
from a11y_harness import check_a11y
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
UP = "http://127.0.0.1:%d/capture?t=%s"
SAID = "Added to today’s journal 14:05"
JOURNAL = "Enter adds it to today’s journal. Esc closes."
JOURNAL_TYPED = "Enter adds it to today’s journal. //fact: saves it about you. Esc closes."  # the hint once a plain line is typed

# the page's own /api/capture* calls are answered here (and recorded); everything else is real
STUB = r"""
window.__posts = [];
const real = window.fetch.bind(window);
window.__reply = (p, b) => p === '/api/capture'
  ? (b.text.includes('BAD') ? {status: 400, json: {error: '//fact line: refused'}}
    : b.text.includes('HTML') ? {status: 400, json: {error: '<b>bold</b> <a href="https://x.example">link</a>'}}
    : b.text.includes('KEYLESS') ? {status: 401, json: {}}
    : b.text.includes('BROKEN') ? {status: 500, json: {}}
    : {json: {kind: 'journal', said: 'Added to today’s journal 14:05'}})
  : {json: {hidden: true}};
window.fetch = (u, o) => {
  const p = new URL(u, location.href).pathname;
  if (!p.startsWith('/api/capture')) return real(u, o);
  const body = JSON.parse(o.body);
  window.__posts.push([p, body, o.headers['X-Keepfold-Token']]);
  const r = window.__reply(p, body);
  return new Promise((res) => setTimeout(() => {
    if (p === '/api/capture') window.__answered = performance.now();
    res(new Response(JSON.stringify(r.json), {status: r.status || 200}));
  }, r.delay || 0));
};
{ // when the box got cleared after a save: stamped by the clearing write itself, not by a poll that a busy runner can starve
  const d = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
  Object.defineProperty(HTMLInputElement.prototype, 'value', {...d, set(v) {
    d.set.call(this, v);
    if (this.id === 'cap' && !v && window.__answered && !window.__cleared) window.__cleared = performance.now();
  }});
}"""
SLOW = "const r0 = window.__reply; window.__reply = (p, b) => ({...r0(p, b), delay: 400});"
TYPE = lambda t: ev(  # noqa: E731
    "(() => { const i = document.getElementById('cap'); i.value = %s; i.dispatchEvent(new Event('input'));"
    " return document.getElementById('cap-hint').textContent; })()" % json.dumps(t)
)
HINT = "[document.getElementById('cap-hint').textContent, document.getElementById('cap-hint').className, document.getElementById('cap').value]"
POSTS = "window.__posts"
ENTER = key("Enter", "Enter", 13)
ESC = key("Escape", "Escape", 27)
OK = until("document.getElementById('cap-hint').classList.contains('ok')")
BAD = until("document.getElementById('cap-hint').classList.contains('bad')")
STATE = "document.querySelector('.cap-mascot').dataset.state"
shown = lambda sel: f"getComputedStyle(document.querySelector('{sel}')).display !== 'none'"  # noqa: E731


@pytest.fixture
def url(live):
    return UP % (live.port, live.token)


def go(tmp_path, url, steps, **cfg) -> dict:
    """run_page with the stub in; a step may be ("label", step), its answer is then out["by"][label]."""
    flat, labels = [], []
    for s in steps:
        lab, st = s if isinstance(s, tuple) else (None, s)
        flat.append(st)
        if st["op"] in ("eval", "until", "ax") and not st.get("skip"):
            labels.append(lab)
    out = run_page(tmp_path, url, flat, init=[STUB, *cfg.pop("init", [])], **cfg)
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )
    out["by"] = {lab: v for lab, v in zip(labels, out["vals"], strict=True) if lab}
    return out


# ---- the files and the route (no browser) ----


def test_the_page_is_served_with_the_key_under_the_app_csp_and_paints_without_the_script(
    live, monkeypatch
):
    st, _, raw, r = call(live, "GET", f"/capture?t={live.token}", token=False)
    assert st == 200 and r.getheader("Content-Security-Policy") == server.CSP and b"{{" not in raw
    assert f'src="./capture-next.js?v={server.build_id()}"'.encode() in raw
    assert f'href="./next.css?v={server.build_id()}"'.encode() in raw  # the app's own tokens CSS
    html = raw.decode()
    # the input, the hint and the eyes are in the HTML, so the first paint needs no script
    assert (
        'id="cap"' in html
        and 'maxlength="1000"' in html
        and 'placeholder="Write a thought or paste a link"' in html
    )
    assert (
        'aria-describedby="cap-hint"' in html
        and 'aria-live="polite"' in html
        and 'class="capture"' in html
    )
    assert f'<span id="cap-msg">{JOURNAL}</span>' in html
    assert re.findall(r"<script\b[^>]*>", html) == [
        '<script type="application/json" id="strings">',
        f'<script type="module" crossorigin src="./capture-next.js?v={server.build_id()}">',
    ]
    assert "<style" not in html and 'style="' not in html
    monkeypatch.setattr(
        type(live), "banner", lambda self: b'<p class="readonly">R</p>'
    )  # /capture never gets {{READONLY}}
    assert b'class="readonly"' not in call(live, "GET", f"/capture?t={live.token}", token=False)[2]
    assert (
        live.token.encode() not in call(live, "GET", "/capture", token=False)[2]
    )  # no key without the key
    for name in ("capture-next.js", "next.css"):
        st, _, body, r = call(live, "GET", f"/{name}?t={live.token}", token=False)
        assert (
            st == 200
            and body == (server.WEB / name).read_bytes()
            and r.getheader("Content-Security-Policy") == server.CSP
        )


def test_the_source_writes_text_only_and_imports_no_react():
    ts = (SRC / "capture.ts").read_text(encoding="utf-8")
    assert not re.search(
        r"innerHTML|outerHTML|insertAdjacentHTML|eval\(|new Function|dangerouslySetInnerHTML|setAttribute\('style'",
        ts,
    )
    assert "textContent" in ts and "react" not in ts.lower() and "base-ui" not in ts
    built = (server.WEB / "capture-next.js").read_text(encoding="utf-8")
    assert "react" not in built.lower() and len(built) < 6000  # vanilla: a few kB, not the app


# ---- the hint line, in both themes (ports test_the_capture_box_says_what_enter_does_saves_and_hides) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("theme", ["day", "night"])
def test_the_hint_names_what_enter_does_and_the_theme_is_the_apps(tmp_path, url, theme):
    kinds = [
        "call mom",
        "  https://example.com/a  ",
        "//fact: I live in Kochi",
        "x //pref: short",
        "//forget: tabs",
        "see https://a.b later",
    ]
    out = go(
        tmp_path,
        url,
        [
            (
                "first",
                ev(
                    "[document.getElementById('cap-hint').textContent, document.activeElement.id, document.documentElement.dataset.theme || null]"
                ),
            ),
            *[(f"k{i}", TYPE(k)) for i, k in enumerate(kinds)],
            (
                "addr",
                ev("[location.pathname, location.search]"),
            ),  # the key was read once and the address cleaned
            ("bg", ev("getComputedStyle(document.body).backgroundColor")),
            (
                "meta",
                ev(
                    "[document.documentElement.lang, document.title, document.querySelectorAll('main').length, document.getElementById('cap').getAttribute('aria-label')]"
                ),
            ),
        ],
        init=[f"localStorage.setItem('keepfold-theme', '{theme}')"],
    )
    by = out["by"]
    assert by["first"] == [JOURNAL, "cap", "light" if theme == "day" else "dark"]
    assert [by[f"k{i}"] for i in range(6)] == [
        JOURNAL_TYPED,
        "Enter saves this link. Esc closes.",
        "Enter saves it about you (//fact). Esc closes.",
        "Enter saves it as your preference (//pref). Esc closes.",
        "Enter forgets it about you (//forget). Esc closes.",
        JOURNAL_TYPED,
    ]
    assert by["addr"] == ["/capture", ""]
    assert by["bg"] == ("rgb(255, 253, 251)" if theme == "day" else "rgb(30, 28, 35)")  # --cardbg
    assert by["meta"] == ["en", "Quick capture", 1, "Quick capture"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_theme_follows_the_storage_event_and_the_legacy_key_is_read(tmp_path, url):
    t = "document.documentElement.dataset.theme || null"
    set_ = lambda k, v: ev(  # noqa: E731
        f"(localStorage.setItem('{k}', '{v}'), window.dispatchEvent(new StorageEvent('storage', {{key: '{k}'}})), {t})"
    )
    out = go(
        tmp_path,
        url,
        [
            ev(t),
            set_("keepfold-theme", "night"),
            set_("keepfold-theme", "day"),
            ev(
                f"(localStorage.removeItem('keepfold-theme'), localStorage.setItem('keepfold-app-theme', 'night'), window.dispatchEvent(new Event('storage')), {t})"
            ),
            ev(f"(localStorage.clear(), window.dispatchEvent(new Event('storage')), {t})"),
        ],
    )
    assert (
        out["vals"]
        == [
            "light",
            "dark",
            "light",
            "dark",
            "light",
        ]
    )  # a chosen theme wins; else the device's scheme (light here), set by the script: the page's script is on, so the script-less media block is off


# ---- a refusal ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_refusal_stays_with_the_torn_glyph_and_the_text_kept(tmp_path, url):
    out = go(
        tmp_path,
        url,
        [
            ("ink0", ev("getComputedStyle(document.getElementById('cap-hint')).color")),
            TYPE("//fact: BAD line"),
            ENTER,
            BAD,
            ("hint", ev(HINT)),
            ("torn", ev(shown(".cap-torn"))),
            ("check", ev(shown(".cap-check"))),
            ("state", ev(STATE)),
            ("ink", ev("getComputedStyle(document.getElementById('cap-hint')).color")),
            ("posts", ev(POSTS)),
            # a fresh open starts clean: the error goes, the text stays, the input has focus
            (
                "reopened",
                ev(
                    "(document.getElementById('cap').blur(), window.dispatchEvent(new Event('focus')), [document.getElementById('cap-hint').textContent, document.getElementById('cap-hint').className, document.activeElement.id, document.getElementById('cap').value])"
                ),
            ),
            TYPE("BAD again"),
            ENTER,
            BAD,
            TYPE("fixed"),  # typing clears the refusal at once
            ("typed", ev(HINT)),
            ("torn_after", ev(shown(".cap-torn"))),
            TYPE("KEYLESS"),
            ENTER,
            BAD,
            ("lost", ev("document.getElementById('cap-msg').textContent")),
            TYPE("BROKEN"),
            ENTER,
            until("document.getElementById('cap-msg').textContent.startsWith('The app')"),
            ("broken", ev("document.getElementById('cap-msg').textContent")),
            # server text is text: no markup, no link
            TYPE("HTML"),
            ENTER,
            until("document.getElementById('cap-msg').textContent.startsWith('<b>')"),
            (
                "html",
                ev(
                    "[document.getElementById('cap-msg').textContent, document.querySelectorAll('#cap-hint b, #cap-hint a').length]"
                ),
            ),
        ],
    )
    by = out["by"]
    assert by["hint"] == ["//fact line: refused", "cap-hint bad", "//fact: BAD line"]
    assert (
        by["torn"] is True and by["check"] is False and by["state"] == "idle"
    )  # glyph, no happy eyes
    assert (
        by["ink"] == by["ink0"] and by["ink"] == "rgb(68, 63, 77)"
    )  # errors are not red: the hint keeps its ink-soft
    assert (
        by["posts"]
        == [["/api/capture", {"text": "//fact: BAD line"}, ""]]  # no script holds the key
    )
    assert by["reopened"] == [
        "Enter saves it about you (//fact). Esc closes.",
        "cap-hint",
        "cap",
        "//fact: BAD line",
    ]
    assert by["typed"] == [JOURNAL_TYPED, "cap-hint", "fixed"] and by["torn_after"] is False
    assert by["lost"] == "This box lost its key. Quit Keepfold and start it again."
    assert by["broken"] == "The app answered 500."
    assert by["html"] == ['<b>bold</b> <a href="https://x.example">link</a>', 0]


# ---- a save: the result, the eyes, the slip, the 1200 ms, clear and hide ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_save_shows_the_result_with_happy_eyes_then_clears_and_hides(tmp_path, url):
    out = go(
        tmp_path,
        url,
        [
            TYPE("call mom"),
            ENTER,
            OK,
            ("saved", ev(HINT)),
            ("check", ev(shown(".cap-check"))),
            ("torn", ev(shown(".cap-torn"))),
            ("state", ev(STATE)),
            (
                "anims",
                ev(
                    "document.getAnimations().map((a) => [a.animationName, a.effect.getTiming().duration])"
                ),
            ),
            ("eyes", ev(f"[{shown('.cap-mascot .mk-arcs')}, {shown('.cap-mascot .mk-eyes')}]")),
            (
                "size",
                ev(
                    "(({width, height}) => [width, height])(document.querySelector('.cap-mascot').getBoundingClientRect())"
                ),
            ),
            until("!document.getElementById('cap').value && !!window.__cleared", 8000),
            ("after", ev(HINT)),
            ("state_after", ev(STATE)),
            (
                "after_eyes",
                ev(f"[{shown('.cap-mascot .mk-arcs')}, {shown('.cap-mascot .mk-eyes')}]"),
            ),
            ("ms", ev("window.__cleared - window.__answered")),
            ("posts", ev(POSTS)),
        ],
    )
    by = out["by"]
    assert by["saved"] == [SAID, "cap-hint ok", "call mom"]  # the text stays while the result shows
    assert by["check"] is True and by["torn"] is False and by["state"] == "saving"
    assert ["cap-slip", 300] in by["anims"] and ["mascot-happy", 150] in by["anims"]
    assert by["eyes"] == [True, False] and by["after_eyes"] == [False, True]
    assert by["size"] == [24, 28]  # the 24 px box mark (Logo geometry), not the eyes-only crop
    assert by["after"] == [JOURNAL, "cap-hint", ""] and by["state_after"] == "idle"
    assert 1150 <= by["ms"] <= 1500  # SHOW_MS is 1200
    posts = by["posts"]
    assert [p[0] for p in posts] == ["/api/capture", "/api/capture/hide"]
    assert (
        posts[0][1] == {"text": "call mom"} and posts[0][2] == posts[1][2] == ""
    )  # the key is the HttpOnly cookie's: the header is empty


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_reduced_motion_keeps_the_eye_change_and_drops_the_slip(tmp_path, url):
    out = go(
        tmp_path,
        url,
        [
            TYPE("call mom"),
            ENTER,
            OK,
            wait(100),
            ("anims", ev(MOVING + ".length")),
            ("state", ev(STATE)),
            ("eyes", ev(f"[{shown('.cap-mascot .mk-arcs')}, {shown('.cap-mascot .mk-eyes')}]")),
            ("slip", ev(shown(".cap-slip"))),
            ("check", ev(shown(".cap-check"))),
            TYPE("BAD"),
            ENTER,
            BAD,
            ("anims_bad", ev(MOVING + ".length")),
            until("!document.getElementById('cap').value || true"),
            wait(1300),
            ("anims_end", ev(MOVING + ".length")),
        ],
        reduced=True,
    )
    by = out["by"]
    assert by["anims"] == 0 and by["anims_bad"] == 0 and by["anims_end"] == 0
    assert by["state"] == "saving" and by["eyes"] == [True, False]  # the eyes still go happy
    assert by["slip"] is False and by["check"] is True


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_enter_with_nothing_or_while_composing_saves_nothing_and_a_second_enter_waits(
    tmp_path, url
):
    out = go(
        tmp_path,
        url,
        [
            ENTER,
            TYPE("   "),
            ENTER,  # empty and blank
            TYPE("typing"),
            ev(
                "document.getElementById('cap').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', isComposing: true, cancelable: true}))"
            ),
            ("none", ev(POSTS)),
            ev(SLOW),
            ENTER,
            ENTER,
            ENTER,
            OK,
            ("one", ev("window.__posts.filter((p) => p[0] === '/api/capture').length")),
        ],
    )
    assert out["by"]["none"] == [] and out["by"]["one"] == 1  # busy blocks a double save


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_esc_and_losing_focus_hide_and_the_text_stays(tmp_path, url):
    out = go(
        tmp_path,
        url,
        [
            TYPE("kept"),
            ESC,
            wait(100),
            ev("window.dispatchEvent(new Event('blur'))"),
            wait(100),
            ("posts", ev(POSTS)),
            ("kept", ev("document.getElementById('cap').value")),
            (
                "default_kept",
                ev(
                    "(document.getElementById('cap').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', cancelable: true})), true)"
                ),
            ),
        ],
    )
    by = out["by"]
    assert [p[0] for p in by["posts"]] == ["/api/capture/hide", "/api/capture/hide"] and by[
        "posts"
    ][0][1] == {}
    assert by["kept"] == "kept"


# ---- the ? line: search what was saved ----

# the recall, size and open calls answered on the page; a hostile title and excerpt come back as text
RECALL = r"""{
const r0 = window.__reply;
const day = (n) => { const d = new Date(Date.now() - n * 864e5); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };
window.__reply = (p, b) => p === '/api/capture/recall'
  ? {json: {hits: b.q.includes('nothing') ? [] : [
      {id: 'evil', title: '<img src=x onerror=window.__pwn=1>', excerpt: 'First <b>excerpt</b>', day: day(0), origin: 'you wrote'},
      {id: 'two', title: 'Second page', excerpt: 'Second excerpt', day: day(3), origin: 'imported'},
      {id: 'three', title: 'Third page', excerpt: 'Third excerpt', day: '2020-12-12', origin: 'an AI wrote'}]}}
  : p === '/api/capture/size' ? {json: {sized: true}}
  : p === '/api/capture/open' ? {json: {opened: true}} : r0(p, b);
}"""
LIST = "document.getElementById('cap-list')"
SHOWN = f"!{LIST}.hidden"
OPTS = f"[...{LIST}.querySelectorAll('[role=option]')].map((o) => [o.id, o.getAttribute('aria-selected'), [...o.children].map((c) => c.textContent)])"
COMBO = "(i => [i.getAttribute('role'), i.getAttribute('aria-expanded'), i.getAttribute('aria-controls'), i.getAttribute('aria-activedescendant')])(document.getElementById('cap'))"
DOWN = key("ArrowDown", "ArrowDown", 40)
ARROW_UP = key("ArrowUp", "ArrowUp", 38)
HELP = "Enter shows what you saved about it. Esc closes."


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_question_mark_line_lists_what_was_saved_and_enter_opens_one(tmp_path, url):
    out = go(
        tmp_path,
        url,
        [
            ("hint", TYPE("?zebra")),
            ("saves_none", ev(POSTS)),
            ENTER,
            until(SHOWN),
            ("said", ev(HINT)),
            ("rows", ev(OPTS)),
            ("combo", ev(COMBO)),
            ("role", ev(f"[{LIST}.getAttribute('role'), {LIST}.getAttribute('aria-label')]")),
            (
                "text_only",
                ev(
                    f"[{LIST}.querySelectorAll('img, b').length, window.__pwn === undefined, {LIST}.querySelector('.cap-t').textContent]"
                ),
            ),
            ("sized", ev(POSTS)),
            DOWN,
            ("one", ev(COMBO)),
            DOWN,
            DOWN,
            DOWN,
            ("clamped", ev(COMBO)),
            ARROW_UP,
            ("up", ev(COMBO)),
            ("sel", ev(OPTS)),
            ENTER,
            until(f"{LIST}.hidden"),
            ("posts", ev(POSTS)),
            ("after", ev(COMBO)),
            ("kept", ev("document.getElementById('cap').value")),
        ],
        init=[RECALL],
    )
    by = out["by"]
    assert by["hint"] == HELP and by["saves_none"] == []
    assert (
        by["said"][1] == "cap-hint"
        and by["said"][0] == "3 saved pages match. Up and Down choose, Enter opens, Esc closes."
    )
    assert [r[0] for r in by["rows"]] == ["cap-o0", "cap-o1", "cap-o2"] and [
        r[1] for r in by["rows"]
    ] == ["true", "false", "false"]
    # title, then meta (the day in words, then where it came from), then the excerpt; markup is text
    assert by["rows"][0][2] == [
        "<img src=x onerror=window.__pwn=1>",
        "today, you wrote",
        "First <b>excerpt</b>",
    ]
    assert (
        by["rows"][1][2][1] == "3 days ago, imported"
        and by["rows"][2][2][1] == "12 Dec 2020, an AI wrote"
    )
    assert by["combo"] == ["combobox", "true", "cap-list", "cap-o0"] and by["role"] == [
        "listbox",
        "Pages you saved",
    ]
    assert by["text_only"] == [0, True, "<img src=x onerror=window.__pwn=1>"]
    assert [p[0] for p in by["sized"]] == ["/api/capture/recall", "/api/capture/size"] and by[
        "sized"
    ][0][1] == {"q": "zebra"}
    assert by["sized"][1][1]["h"] >= 120 and by["sized"][0][2] == by["sized"][1][2] == ""
    assert by["one"][3] == "cap-o1" and by["clamped"][3] == "cap-o2" and by["up"][3] == "cap-o1"
    assert [r[1] for r in by["sel"]] == ["false", "true", "false"]
    assert [p[0] for p in by["posts"]] == [
        "/api/capture/recall",
        "/api/capture/size",
        "/api/capture/open",
    ] and by["posts"][2][1] == {"id": "two"}
    assert (
        by["after"] == [None, None, None, None] and by["kept"] == "?zebra"
    )  # the list is gone, the text stays as after Esc


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_editing_or_esc_clears_the_list_nothing_found_is_said_and_a_bare_question_mark_asks_nothing(
    tmp_path, url
):
    out = go(
        tmp_path,
        url,
        [
            TYPE("?"),
            ENTER,
            wait(150),
            ("bare", ev(POSTS)),
            TYPE("?nothing"),
            ENTER,
            until("document.getElementById('cap-hint').textContent.startsWith('Nothing')"),
            ("none", ev(f"[{HINT}, {SHOWN}]")),
            TYPE("?zebra"),
            ("typed", ev(HINT)),
            ENTER,
            until(SHOWN),
            TYPE("?zebr"),
            ("edited", ev(f"[{SHOWN}, {COMBO}]")),
            ("hint_back", ev(HINT)),
            ENTER,
            until(SHOWN),
            ESC,
            wait(100),
            ("esc", ev(f"[{SHOWN}, {COMBO}]")),
            ("kept", ev("document.getElementById('cap').value")),
            ENTER,
            until(SHOWN),
            ("again", ev(f"{LIST}.children.length")),
            ev("window.dispatchEvent(new Event('blur'))"),
            wait(100),
            ("blur", ev(SHOWN)),
            (
                "sizes",
                ev(
                    "window.__posts.filter((p) => p[0] === '/api/capture/size').map((p) => p[1].h > 0)"
                ),
            ),
        ],
        init=[RECALL],
    )
    by = out["by"]
    assert by["bare"] == []  # "?" alone asks nothing
    assert by["none"][0][0] == "Nothing saved matches that yet." and by["none"][1] is False
    assert (
        by["typed"][0] == HELP
        and by["hint_back"][0] == "Enter shows what you saved about it. Esc closes."
    )
    assert by["edited"][0] is False and by["edited"][1] == [
        None,
        None,
        None,
        None,
    ]  # editing clears the rows
    assert (
        by["esc"][0] is False and by["kept"] == "?zebr" and by["again"] == 3 and by["blur"] is False
    )
    assert (
        by["sizes"] == [True, False, True, True]
    )  # up for the rows, back to the base when an edit clears them (Esc and blur: the app shrinks it as it hides)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_list_moves_nothing_under_reduced_motion_and_a_plain_line_is_still_saved(tmp_path, url):
    out = go(
        tmp_path,
        url,
        [
            TYPE("?zebra"),
            ENTER,
            until(SHOWN),
            DOWN,
            wait(100),
            # reduced motion keeps the 120 ms fades (opacity and colours) and drops movement: no other animation runs, and the row cannot move.
            # A transition of border-color reports its four longhands (border-bottom-color ...): a read within 120 ms of a colour change saw one and failed on a slow runner.
            (
                "anims",
                ev(
                    "document.getAnimations().filter((a) => !(a instanceof CSSTransition) || !/^(opacity|background-color|color|border-(top|right|bottom|left)-color|outline-color|fill|stroke)$/.test(a.transitionProperty)).length"
                ),
            ),
            (
                "transition",
                ev(f"getComputedStyle({LIST}.querySelector('.cap-opt')).transitionProperty"),
            ),
            TYPE("call mom"),
            ENTER,
            OK,
            ("saved", ev(HINT)),
        ],
        init=[RECALL],
        reduced=True,
    )
    by = out["by"]
    assert by["anims"] == 0 and "transform" not in by["transition"]
    assert by["saved"][0] == SAID and by["saved"][1] == "cap-hint ok"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_real_line_is_saved_through_the_app(tmp_path, url):
    # no stub for the answer: the app's own /api/capture and /api/capture/hide
    run = run_page(
        tmp_path,
        url,
        [
            ev(
                "(() => { const i = document.getElementById('cap'); i.value = 'call mom'; i.dispatchEvent(new Event('input')); return 1; })()"
            ),
            ENTER,
            OK,
            ev(HINT),
            until("!document.getElementById('cap').value", 3000),
            ev(HINT),
        ],
    )
    assert run["errors"] == [] and run["csp"] == []
    saved, after = run["vals"][-3], run["vals"][-1]
    assert (
        saved[1] == "cap-hint ok"
        and re.match(r"Added to today.s journal", saved[0])
        and saved[2] == "call mom"
    )
    assert after == [JOURNAL, "cap-hint", ""]


# ---- the first paint ----

PAINT = """new Promise((done) => { const n = performance.getEntriesByType('navigation')[0];
  const at = []; const tick = (t) => { at.push(t); if (at.length < 9) return requestAnimationFrame(tick);
    const gaps = at.slice(1).map((x, i) => x - at[i]).sort((x, y) => x - y);  // this runner's frame length, measured on the page
    done({paint: Object.fromEntries(performance.getEntriesByType('paint').map((p) => [p.name, p.startTime])),
      responseEnd: n.responseEnd, dcl: n.domContentLoadedEventEnd, load: n.loadEventStart, script: window.__script_at, frame: gaps[gaps.length >> 1]}); };
  requestAnimationFrame(tick); })"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_first_paint_comes_inside_one_frame_of_load(tmp_path, url):
    # A headless browser's very first frame comes late whatever the page is, so the numbers are of eight warm loads of the page, each read from its own paint entries.
    # A loaded runner delays some loads by whole frames (CI once read 16, 53, 106, 109, 128 ms), so the claim is of the best loads, not the median: load delay is noise added
    # to the paint, never taken from it, so the fastest few show what the page costs.
    steps = [wait(1000)]
    for i in range(8):
        steps += [
            {"op": "goto", "url": f"{url}&n={i}"},
            until("performance.getEntriesByType('paint').length >= 2", 5000),
            ("p", ev(PAINT)),
        ]
    out = go(tmp_path, url, steps)
    runs = [v for v in out["vals"] if isinstance(v, dict)]
    after_load = sorted(v["paint"]["first-contentful-paint"] - v["load"] for v in runs)
    after_response = sorted(v["paint"]["first-contentful-paint"] - v["responseEnd"] for v in runs)
    frame = max(
        16.7, sorted(v["frame"] for v in runs)[len(runs) // 2]
    )  # in frames, not ms: a slow runner has longer frames
    print(
        "FIRST PAINT ms after load:",
        [round(x, 1) for x in after_load],
        "after the response:",
        [round(x, 1) for x in after_response],
    )
    # the paint needs only the HTML and the stylesheet (the markup is static), so it lands with the load
    # event: at best before it, never more than a frame or two after, and far inside the 400 ms threshold
    assert after_load[0] <= 2 * frame, (
        after_load,
        frame,
    )  # one of the five painted within two frames of load: the load task ends mid-frame, then comes the next vsync and its draw
    assert after_load[1] <= 3 * frame, (
        after_load,
        frame,
    )  # and the second best is within three frames: not a fluke
    assert after_response[1] < 9 * frame, (after_response, frame)


# ---- accessibility: the P2-2 harness on the states, light, dark and forced colours, 320 px and 200 % ----

READY = (
    "!!document.getElementById('cap') && document.getElementById('cap-hint').textContent.length > 0"
)
# put the page in a state: polled until true, so it installs the stubs once and presses Enter until the
# module script (a later task than the static markup) has attached its listener; the 1200 ms timer is held
FREEZE = "if (!window.__held && document.getElementById('cap')) { window.__held = 1; const st = window.setTimeout; window.setTimeout = (f, ms, ...a) => (ms === 1200 ? 0 : st(f, ms, ...a));"
FETCH = " window.fetch = (u) => Promise.resolve(new Response(JSON.stringify(%s), {status: %d})); } "
PRESS = "const i = document.getElementById('cap'); const h = document.getElementById('cap-hint'); if (i && window.__held && !h.classList.contains('%s')) { i.value = '%s'; i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', cancelable: true})); } "
SAVE = PRESS % ("ok", "call mom")
REFUSE = PRESS % ("bad", "//fact: BAD line")
STATES = {
    "idle": READY,
    "typed": "(() => { const i = document.getElementById('cap'); if (!i) return false; i.value = '//fact: I live in Kochi'; i.dispatchEvent(new Event('input')); return document.getElementById('cap-hint').textContent.includes('(//fact)'); })()",
    "saved": "(() => { "
    + FREEZE
    + FETCH % ('{kind: "journal", said: "Added to today’s journal 14:05"}', 200)
    + SAVE
    + " return document.getElementById('cap-hint').classList.contains('ok'); })()",
    "listed": "(() => { if (!window.__listed) { window.__listed = 1; window.fetch = (u) => Promise.resolve(new Response(JSON.stringify({hits: [{id: 'a', title: 'Array basics', excerpt: 'Two pointers walk the array', day: '2026-12-12', origin: 'you wrote'}, {id: 'b', title: 'Sorting', excerpt: 'Merge sort', day: '2026-12-01', origin: 'imported'}]}), {status: 200})); } const i = document.getElementById('cap'); if (!i) return false; if (!document.querySelector('#cap-list:not([hidden])')) { i.value = '?array'; i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', cancelable: true})); } return !!document.querySelector('#cap-list:not([hidden]) [role=option]'); })()",
    "refused": "(() => { "
    + FREEZE
    + FETCH % ('{error: "//fact line: refused"}', 400)
    + REFUSE
    + " return document.getElementById('cap-hint').classList.contains('bad'); })()",
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_state_passes_the_accessibility_harness(tmp_path, url, state):
    report = check_a11y(url, tmp_path, ready_js=STATES[state])
    assert report["problems"] == [], report["problems"]


# ---- screenshots (set KEEPFOLD_SHOTS=<folder>) ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    for scheme, theme in (("light", "day"), ("dark", "night")):
        for w, h in ((1440, 900), (320, 700), (560, 120)):
            for state, steps in {
                "idle": [],
                "typed": [TYPE("//pref: short answers first")],
                "saved": [TYPE("call mom"), ENTER, OK, wait(380)],
                "refused": [TYPE("//fact: BAD line"), ENTER, BAD, wait(100)],
                "slip": [TYPE("call mom"), ENTER, OK, wait(110)],
            }.items():
                if state == "slip" and w != 560:
                    continue
                shot = {"op": "shot", "path": str(d / f"{state}-{scheme}-{w}.png")}
                out = go(
                    tmp_path,
                    url,
                    [wait(250), {"op": "viewport", "w": w, "h": h}, *steps, shot],
                    init=[f"localStorage.setItem('keepfold-theme', '{theme}')"],
                )
                assert out["errors"] == []
    out = go(
        tmp_path,
        url,
        [
            wait(250),
            TYPE("call mom"),
            ENTER,
            OK,
            wait(380),
            {"op": "shot", "path": str(d / "saved-reduced-light-1440.png")},
        ],
        reduced=True,
    )
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_with_no_theme_chosen_a_dark_device_gets_the_dark_box_and_the_hint_names_fact_after_a_keystroke(
    tmp_path, url
):
    scheme = {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "dark"}]}
    out = go(
        tmp_path,
        url,
        [
            scheme,
            until("document.documentElement.dataset.theme === 'dark'"),
            until_skip(ANIMS_DONE),  # the box eases from the day card to the night one
            ("bg", ev("getComputedStyle(document.body).backgroundColor")),
            ("ph", ev("document.getElementById('cap').placeholder")),
            ("idle", ev("document.getElementById('cap-hint').textContent")),
            ("typed", TYPE("call mom")),
            (
                "mark",
                ev(
                    "[document.querySelector('.cap-mascot').getAttribute('width'), document.querySelector('.cap-mascot').getBoundingClientRect().height > 20]"
                ),
            ),
        ],
    )
    by = out["by"]
    assert by["bg"] == "rgb(30, 28, 35)"  # --cardbg at night: not a white sheet
    assert by["ph"] == "Write a thought or paste a link" and by["idle"] == JOURNAL
    assert by["typed"] == JOURNAL_TYPED
    assert by["mark"] == ["24", True]  # the 24 px box mark, not a bare black rectangle


# ---- the row under the hint: Keep, Close, Pin, the counter from 800, the prefix chips ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_keep_close_pin_counter_and_chips(tmp_path, url):
    out = go(
        tmp_path,
        url,
        [
            ("keep_empty", ev("document.getElementById('cap-keep').disabled")),
            ev("(document.querySelector('[data-prefix=\"//fact:\"]').click(), true)"),
            ("chip", ev("document.getElementById('cap').value")),
            ("keep_typed", ev("document.getElementById('cap-keep').disabled")),
            ("count_short", ev("document.getElementById('cap-count').hidden")),
            ev(
                "(document.getElementById('cap').value = 'x'.repeat(850), document.getElementById('cap').dispatchEvent(new Event('input')), true)"
            ),
            ("count", ev("document.getElementById('cap-count').textContent")),
            ev("(document.getElementById('cap-pin').click(), true)"),
            ("pinned", ev("document.getElementById('cap-pin').getAttribute('aria-pressed')")),
            ev("window.dispatchEvent(new Event('blur'))"),
            wait(100),
            ("after_blur", ev(POSTS)),
            ev("(document.getElementById('cap-close').click(), true)"),
            wait(100),
            ("after_close", ev(POSTS)),
        ],
    )
    by = out["by"]
    assert by["keep_empty"] is True and by["keep_typed"] is False
    assert by["chip"] == "//fact:" and by["count_short"] is True
    assert by["count"] == "850/1000" and by["pinned"] == "true"
    assert all(
        p[0] != "/api/capture/hide" for p in by["after_blur"]
    )  # a pinned box survives the blur
    assert by["after_close"][-1][0] == "/api/capture/hide"
