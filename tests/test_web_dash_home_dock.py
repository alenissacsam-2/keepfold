# ruff: noqa: E501, F811
"""The Home dock's chat (web/src/dash/home/HomeDock.tsx): the old quick chat's checks, on the dock. The answer streams as
text whatever the chunks, a question is asked once and not in the middle of a composition, and every failure says
what went wrong in the server's words with the page that fixes it. Same driver and stubs as _web_dash_home_tiles_helpers."""

import json
import os
import random

import pytest
from _web_dash_helpers import E, U, run, url  # noqa: F401  (url: a fixture)
from _web_dash_home_tiles_helpers import HOME, SET, student
from _web_shell_helpers import click, key, until, wait
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash_home import app
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

CHAT_EVENTS = [
    {"id": "chat-1"},
    {"t": "tok", "s": "A limit é日本 "},
    {
        "t": "tok",
        "s": "says **f(x)** heads, see [[notes/series]] and [[nope]] [bad](http://evil.example) ![i](http://evil.example/p.png).",
    },
    {
        "t": "src",
        "sources": [
            {"n": 1, "title": "Limits and continuity", "path": "notes/limits.md"},
            {"n": 2, "title": "Gone", "path": "x.md"},
        ],
    },
]
OUT = "document.querySelector('.hm-answer [aria-live]')"
STREAM = """window.__chat = () => { const b = new TextEncoder().encode(window.__lines.map((l) => JSON.stringify(l) + '\\n').join('')), cuts = window.__cuts.slice().sort((x, y) => x - y);
  const parts = []; let at = 0; for (const c of [...cuts, b.length]) { if (c > at) parts.push(b.slice(at, c)); at = Math.max(at, c); }
  return new Response(new ReadableStream({ start(c) { for (const p of parts) c.enqueue(p); c.close(); } }), { status: 200 }); };
window.__lines = LINES; window.__cuts = [];
window.__ask = async (cuts, text) => { window.__cuts = cuts; window.__setv(text || 'What is a limit?'); const n = (window.__chatBodies || []).length;
  document.querySelector('.ks-send').click();
  for (let i = 0; i < 200 && !((window.__chatBodies || []).length > n && document.querySelector('.ks-dock-input').value === '' && OUT && OUT.getAttribute('aria-busy') === 'false'); i++) await new Promise((r) => setTimeout(r, 25));
  return OUT.innerHTML; };""".replace("OUT", OUT)


def test_the_dock_streams_the_answer_as_text_the_same_whatever_the_chunks(tmp_path, url):
    """A seeded property: the NDJSON body cut anywhere (inside a line, inside a multi-byte character) gives the same
    answer. KEEPFOLD_CHAT_SEED=<n> replays a run."""
    seed = int(os.environ.get("KEEPFOLD_CHAT_SEED", random.SystemRandom().randrange(1 << 30)))
    rng = random.Random(seed)
    size = len("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in CHAT_EVENTS).encode()) + 40
    runs = [[] for _ in range(2)] + [
        sorted(rng.sample(range(1, size), rng.randint(1, 12))) for _ in range(10)
    ]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SET),
            E(
                "stream",
                STREAM.replace("LINES", json.dumps(CHAT_EVENTS, ensure_ascii=False)) + " 1",
            ),
            E(
                "label",
                "[document.querySelector('.ks-dock-input').getAttribute('aria-label'), document.querySelector('.ks-dock-input').autocomplete]",
            ),
            E("first", f"window.__ask({json.dumps(runs[0])})"),
            E(
                "sem",
                "[document.querySelector('.hm-answer .md').textContent, [...document.querySelectorAll('.hm-answer button.wl')].map((b) => b.textContent), [...document.querySelectorAll('.hm-answer .wl-missing')].map((b) => b.textContent), "
                "document.querySelectorAll('.hm-answer .md a, .hm-answer img, .hm-answer script').length, [...document.querySelectorAll('.hm-answer .hm-chips li > *')].map((c) => [c.tagName, c.textContent, c.getAttribute('aria-label')])]",
            ),
            E("bodies", "window.__chatBodies"),
            E("cleared", "document.querySelector('.ks-dock-input').value"),
            E(
                "many",
                f"(async () => {{ const all = []; for (const c of {json.dumps(runs[1:])}) all.push(await window.__ask(c)); return all; }})()",
            ),
            click(".hm-chips button"),
            E("reader", "document.body.dataset.reader"),
            E("last", "window.__chatBodies.map((b) => b.id)"),
        ],
        init=app(student(), ""),
    )
    v = out["by"]
    assert v["label"] == ["Ask or keep anything", "off"]
    assert v["sem"][0] == "A limit é日本 says f(x) heads, see Series and nope bad .", v["sem"][
        0
    ]  # the link keeps its label, the image is gone
    assert v["sem"][1:4] == [["Series"], ["nope"], 0] and v["sem"][4] == [
        ["BUTTON", "1 Limits and continuity", "Open source 1: Limits and continuity"],
        ["SPAN", "2 Gone", None],
    ]
    assert v["bodies"][0] == {"id": None, "text": "What is a limit?"} and v["cleared"] == ""
    assert all(h == v["first"] for h in v["many"]), f"KEEPFOLD_CHAT_SEED={seed}"
    assert v["reader"] == "notes/limits" and set(v["last"][1:]) == {
        "chat-1"
    }  # the chat id comes back with the next question
    assert out["errors"] == [] and out["csp"] == []


def test_the_dock_says_thinking_asks_once_and_waits_for_enter_outside_a_composition(tmp_path, url):
    hold = "window.__chat = () => new Promise((r) => { window.__release = r; }); 1"
    release = "window.__release(new Response(JSON.stringify({ t: 'text', s: 'Done.' }) + '\\n', { status: 200 })); 1"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("hold", hold),
            click(".ks-dock-input"),
            key("q", "KeyQ", 81),
            # Enter in the middle of a composition is not a question
            E(
                "ime",
                "document.querySelector('.ks-dock-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true })); (window.__chatBodies || []).length",
            ),
            key("Enter", "Enter", 13),
            U("busy", f"!!{OUT} && {OUT}.getAttribute('aria-busy') === 'true'"),
            E("thinking", f"{OUT}.textContent"),
            key("Enter", "Enter", 13),
            E("once", "window.__chatBodies.length"),
            E("release", release),
            U(
                "done",
                f"{OUT}.getAttribute('aria-busy') === 'false' && {OUT}.textContent === 'Done.'",
            ),
            E("kept", "document.querySelector('.ks-dock-input').value"),
        ],
        init=app(student(), ""),
    )
    v = out["by"]
    assert v["ime"] == 0 and v["thinking"] == "Thinking…" and v["once"] == 1 and v["kept"] == ""
    assert out["errors"] == [] and out["csp"] == []


@pytest.mark.parametrize(
    "body, want, kept",
    [
        (
            "JSON.stringify({ t: 'err', code: 'no_local_model', message: 'No model is loaded.' }) + '\\n'",
            ("No model is loaded. Set up a local model", "#llm"),
            "q",
        ),
        (
            "JSON.stringify({ t: 'err', code: 'not_set_up', message: 'Keepfold is not set up.' }) + '\\n'",
            ("Keepfold is not set up. Finish setup", "#setup"),
            "q",
        ),
        (
            "JSON.stringify({ t: 'err', code: 'x', message: 'The model said no.' }) + '\\n'",
            ("The model said no.", None),
            "q",
        ),
        ("JSON.stringify({ t: 'text', s: '' }) + '\\n'", ("No answer.", None), ""),
        ("'{broken'.concat('\\n')", ("Expected property name", None), "q"),
    ],
)
def test_the_dock_shows_each_failure_in_the_servers_words_with_the_page_that_fixes_it(
    tmp_path, url, body, want, kept
):
    ask = f"(async () => {{ window.__setv('q'); document.querySelector('.ks-send').click(); for (let i = 0; i < 400 && !({OUT} && {OUT}.getAttribute('aria-busy') === 'false'); i++) await new Promise((r) => setTimeout(r, 25)); await new Promise((r) => setTimeout(r, 50)); const p = document.querySelector('.hm-answer [aria-live] p'); return [p ? p.textContent : '', p && p.querySelector('a') ? p.querySelector('a').getAttribute('href') : null, document.querySelector('.ks-dock-input').value]; }})()"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SET),
            E("fail", f"window.__chat = () => new Response({body}, {{ status: 200 }}); 1"),
            E("got", ask),
        ],
        init=app(student(), ""),
    )
    text, href, left = out["by"]["got"]
    assert (
        want[0] in text and href == want[1] and left == kept
    )  # a failed question stays for another try
    assert out["errors"] == [] and out["csp"] == []


def test_the_dock_failures_of_the_app_itself_and_the_nudges_when_nothing_is_set_up(tmp_path, url):
    ask = f"(async () => {{ window.__setv('q'); document.querySelector('.ks-send').click(); for (let i = 0; i < 400 && !({OUT} && {OUT}.getAttribute('aria-busy') === 'false'); i++) await new Promise((r) => setTimeout(r, 25)); await new Promise((r) => setTimeout(r, 50)); return {OUT}.textContent; }})()"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            click(".ks-dock-input"),
            wait(300),
            E("idle", "document.querySelector('.hm-answer') === null"),  # focus alone opens nothing
            E("setv", SET),
            E(
                "http",
                "window.__chat = () => ({ status: 409, json: { error: 'Wait: Indexing is still running.' } }); 1",
            ),
            E("h", ask),
            E("down", "window.__chat = () => { throw new TypeError('Failed to fetch'); }; 1"),
            E("d", ask),
            U("need", "!!document.querySelector('.hm-answer > .hm-need-line')"),
            E("t", "document.querySelector('.hm-answer > .hm-need-line').textContent"),
        ],
        init=app(student(), "window.__stub['/api/chat'] = { missing: ['llm'], loads: null };"),
    )
    v = out["by"]
    assert v["idle"] is True
    assert v["h"] == "Wait: Indexing is still running." and v["d"] == "The app is not answering."
    assert (
        v["t"]
        == "No local model is set up yet, so this chat can only count and list what Keepfold keeps: your notes, saved chats, browsing and study. Set up a local model"
    )
    ask = f"(async () => {{ window.__setv('q'); document.querySelector('.ks-send').click(); for (let i = 0; i < 400 && !({OUT} && {OUT}.getAttribute('aria-busy') === 'false'); i++) await new Promise((r) => setTimeout(r, 25)); await new Promise((r) => setTimeout(r, 50)); return {OUT}.textContent; }})()"
    loads = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(300),
            click(".ks-dock-input"),
            E("setv", SET),
            E(
                "http",
                "window.__chat = () => ({ status: 409, json: { error: 'Wait: Indexing is still running.' } }); 1",
            ),
            E("h", ask),  # the note comes with the answer to a question
            U("loads", "!!document.querySelector('.hm-answer > .hm-need-line')"),
            E(
                "t",
                "[document.querySelector('.hm-answer > .hm-need-line').textContent, document.querySelector('.hm-answer > .hm-need-line a').getAttribute('href')]",
            ),
        ],
        init=app(student(), "window.__stub['/api/chat'] = { missing: [], loads: 'Qwen 2B' };"),
    )
    assert loads["by"]["t"] == [
        "Qwen 2B is set up; LM Studio loads it into memory when you ask. To turn it off: Local model.",
        "#llm",
    ]
