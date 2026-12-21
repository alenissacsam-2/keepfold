# ruff: noqa: E501, F811
"""Chat in the React build (web/src/screens/chat.tsx, web/src/chat/), in a real
headless Chrome or Edge under the app's CSP, driven by tests/shell_driver.cjs. Ports every test of
test_app_js.py (examples that need no model, attach and drop, the evidence line, the model-off line, the
"#" picker in both themes, the every-control sweep, follow and Esc and Copy and focus, the double click
on Send, focus after redraws) and adds a test per state the design names. The page's fetch is stubbed
(routes by path and query, and POST /api/chat as a stream the test feeds); the rest reaches the real app.
Skipped without node 22+ or a Chromium browser."""

import json
import os
import re
from datetime import datetime
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    DIALOG_OPEN,
    TIMEZONES,
    click,
    days_init,
    ev,
    key,
    live,
    run_page,
    until,
    url,
    wait,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3chat-shots"))

CHAT_STUB = r"""
(() => {
  const prev = window.fetch.bind(window);
  const now = new Date().toISOString();
  const settings = {length: 'normal', temperature: 0.5, passages: 6, sources: {notes: true, chats: true, browsing: true, private: true}, history: true};
  const chats = [{id: 'c1', title: 'Heaps', updated: now, count: 2}, {id: 'c2', title: 'Graphs <b>x</b>', updated: '2020-01-02T12:00:00Z', count: 2}];
  const src1 = {n: 1, path: 'notes/heap.md', title: 'Heap', kind: 'note', at: 0, len: 10};
  window.__log = []; window.__stream = null; window.__n = 0; window.__xhrs = []; window.__clip = [];
  window.__r = {
    '/api/chat': {vault: true, missing: [], llm_error: null, loads: null, model: 'qwen3.5-2b', settings, chats, files: []},
    '/api/chat/list': {chats},
    '/api/chat/get?id=c1': {id: 'c1', remembers: 0, messages: [
      {role: 'user', text: 'what is a heap?'},
      {role: 'assistant', text: 'A heap is a tree [1].', model: 'm', seconds: 3, sources: [src1], certainty: 'grounded'}]},
    '/api/chat/get?id=c2': {id: 'c2', remembers: 1, messages: [
      {role: 'user', text: 'graphs?'}, {role: 'assistant', text: 'Nodes and edges.', model: 'm'},
      {role: 'user', text: 'and trees?'}, {role: 'assistant', text: 'Graphs without cycles.', model: 'm'}]},
    '/api/chat/passage': {path: 'notes/heap.md', title: 'Heap <i>notes</i>', kind: 'note', heading: 'Basics', text: 'A heap keeps the smallest on top. <img src=x>'},
    '/api/chat/settings': (b) => { Object.assign(settings, b, b.sources ? {sources: {...settings.sources, ...b.sources}} : {}); return {...settings}; },
    '/api/chat/delete': (b) => ({deleted: b.all ? 2 : 1}),
    '/api/chat/pages': {pages: []},
    '/api/chat/attach': {id: 'f1', name: 'notes.pdf', unit: 'page', count: 12, cut: 0, saved: null},
    '/api/chat/file/save': {files: [{id: 'f1', name: 'notes.pdf', unit: 'page', count: 12, cut: 0, saved: {title: 'Notes', path: 'imports/docs/notes.md'}}]},
    '/api/chat/file/remove': {files: []},
    '/api/chat/eval': {ok: true}, '/api/open': {ok: true}, '/api/llm/load': {ok: true}, '/api/home/unlock': {unlocked: false, message: 'Private items stay hidden.'},
  };
  window.fetch = (u, o) => {
    const url = new URL(u, location.href), p = url.pathname, k = p + url.search;
    const post = o && o.method === 'POST';
    if (!p.startsWith('/api/chat') && p !== '/api/import/upload' && window.__r[k] === undefined && window.__r[p] === undefined) return prev(u, o);
    if (p === '/api/import/upload') { window.__xhrs.push({m: o.method, u: p, h: o.headers, size: o.body && o.body.size}); return window.__sleep(400).then(() => new Response(JSON.stringify({upload: 'u1'}), {status: 200})); }
    const body = post && o.body ? JSON.parse(o.body) : undefined;
    window.__log.push({m: post ? 'POST' : 'GET', u: k, b: body});
    if (p === '/api/chat' && post) {
      window.__n += 1;
      if (window.__fail) return Promise.resolve(new Response(JSON.stringify(window.__fail.json), {status: window.__fail.status}));
      if (window.__netfail) return Promise.reject(new TypeError('Failed to fetch'));
      const enc = new TextEncoder(); let ctl;
      const stream = new ReadableStream({start(c) { ctl = c; }});
      window.__stream = {n: window.__n, aborted: false, push: (...evs) => evs.forEach((e) => ctl.enqueue(enc.encode(JSON.stringify(e) + '\n'))), end: () => ctl.close()};
      if (o.signal) o.signal.addEventListener('abort', () => { window.__stream.aborted = true; try { ctl.error(new DOMException('aborted', 'AbortError')); } catch (e) { /* closed */ } });
      return Promise.resolve(new Response(stream, {status: 200}));
    }
    let s = window.__r[k];
    if (s === undefined) s = window.__r[p];
    if (s === undefined) return prev(u, o);
    return Promise.resolve(typeof s === 'function' ? s(body) : s).then((v) => {
      if (v === 'fail') throw new TypeError('Failed to fetch');
      return new Response(JSON.stringify(v.json === undefined ? v : v.json), {status: v.status || 200});
    });
  };
  Object.defineProperty(navigator, 'clipboard', {value: {writeText: (t) => { window.__clip.push(t); return Promise.resolve(); }}, configurable: true});
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
  window.__type = (v) => { const ta = document.getElementById('chat-input'); ta.focus(); setter.call(ta, v); ta.dispatchEvent(new Event('input', {bubbles: true})); };
  window.__send = () => (document.getElementById('chat-send').getAttribute('aria-label') === 'Send' ? 'Send' : 'Stop'); // the button is an icon: its name is the word
  window.__sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // type a question, send it, answer with `evs`, close the stream; resolves with the number of answers on screen
  window.__ask = async (q, evs, keep) => {
    const n0 = window.__n; window.__type(q); document.getElementById('chat-send').click();
    while (window.__n === n0) await window.__sleep(20);
    if (window.__stream && window.__stream.n === window.__n) { window.__stream.push(...evs); if (!keep) window.__stream.end(); }
    await window.__sleep(200);
    return document.querySelectorAll('.msg.bot').length;
  };
  window.__file = (name, bytes) => { const dt = new DataTransfer(); dt.items.add(new File([new Uint8Array(bytes)], name)); return dt; };
  window.__drop = (name, bytes) => document.querySelector('.chat-sheet').dispatchEvent(new DragEvent('drop', {dataTransfer: window.__file(name, bytes), bubbles: true, cancelable: true}));
  window.__pickFile = (name, bytes) => { const i = document.getElementById('chat-file'); i.files = window.__file(name, bytes).files; i.dispatchEvent(new Event('change', {bubbles: true})); };
})();
"""
INPUT = "document.getElementById('chat-input')"
FOCUS = "document.getElementById('chat-input').focus(); 0"
CHAT_READY = until("!!document.getElementById('chat-input')", 8000)
BOT = "[...document.querySelectorAll('.msg.bot')].pop()"
LOGCALLS = "window.__log.filter((c) => c.m === 'POST' && c.u === '%s').map((c) => c.b)"
TOAST = "((document.querySelector('.toast .toast-msg') || {}).textContent || null)"
TO_STATUS = {"op": "eval", "js": "location.hash = '#status'", "skip": True}
TO_CHAT = {"op": "eval", "js": "location.hash = '#chat'", "skip": True}
START = {"t": "start", "model": "m"}


class Run:
    """Steps with names: `r.ev("name", js)` keeps its answer under `name`; `r.go(...)` runs them."""

    def __init__(self):
        self.steps: list[dict] = []
        self.names: list[str] = []

    def ev(self, name, js):
        if isinstance(js, (list, tuple)):
            js = "[" + ", ".join(js) + "]"
        self.steps.append(ev(js))
        self.names.append(name)
        return self

    def until(self, js, ms=5000):
        self.steps.append(until(js, ms))
        self.names.append("_until")
        return self

    def do(self, *steps):
        for s in steps:
            self.steps.append(s)
            if s["op"] in ("eval", "until") and not s.get(
                "skip"
            ):  # these answer: keep the answers aligned
                self.names.append("_x")
        return self

    def js(self, code):  # run, keep nothing
        self.steps.append({"op": "eval", "js": code, "skip": True})
        return self

    def go(self, tmp_path, url, hash_="#chat", **cfg):
        out = run_page(
            tmp_path,
            url + hash_,
            [CHAT_READY, *self.steps],
            init=cfg.pop("init", [CHAT_STUB]),
            **cfg,
        )
        vals = iter(out["vals"][1:])
        got = {}
        for n in self.names:
            v = next(vals)
            if not n.startswith("_"):
                got[n] = v
        assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
            out["errors"],
            out["csp"],
            out["styles"],
        )
        got["_out"] = out
        return got


def say(*events):  # JS list literal of stream events
    return json.dumps(list(events))


SLOW = pytest.mark.slow
GROUP = pytest.mark.xdist_group("browser")


# ---- static: the examples, the words, the sinks ----

DATA_EXAMPLES = [
    "Which sites did I visit yesterday?",
    "What should I study today?",
    "What is due for review?",
    "Where am I weak?",
]


def test_data_examples_need_no_model():
    """Each example shown while the search or local model is missing is one that chat.reply
    answers from Keepfold's own data (a site list or a study question)."""
    from keepfold import chat, chat_study

    js = (SRC / "screens" / "chat.tsx").read_text(encoding="utf-8")
    m = re.search(r"const DATA_EXAMPLES = \[(.*?)\];", js, re.DOTALL)
    assert re.findall(r"'([^']*)'", m[1]) == DATA_EXAMPLES
    for q in DATA_EXAMPLES:
        sites = chat._SITES_Q.search(q) and chat._LIST_Q.search(q)
        assert sites or chat_study.kind(q) is not None, q


def test_chat_source_has_no_html_sinks_and_no_second_markdown():
    """Chat text and note text are untrusted: text nodes only (no innerHTML, no dangerouslySetInnerHTML,
    no eval, no style attribute string) in every file of the screen."""
    files = [SRC / "screens" / "chat.tsx", *(SRC / "chat").glob("*.tsx")]
    for f in files:
        t = f.read_text(encoding="utf-8")
        assert not re.search(
            r"innerHTML|outerHTML|insertAdjacentHTML|dangerouslySetInnerHTML|\beval\(|new Function|setAttribute\('style'|<style|style=\"",
            t,
        ), f.name
    md = (SRC / "chat" / "Md.tsx").read_text(encoding="utf-8")
    assert "href" not in md and "<a " not in md and "<img" not in md  # never a link or an image
    assert "from '../dash/md'" in md and "'**'" not in md  # the shared md(), no renderer of its own


# ---- the empty chat, a vault-less chat, a missing piece ----


@SLOW
@GROUP
def test_the_empty_chat_asks_with_example_chips_that_fill_the_box_and_a_missing_piece_names_its_fix(
    tmp_path, url
):
    r = Run()
    r.ev(
        "empty",
        "[document.querySelector('.chat-empty p').textContent, [...document.querySelectorAll('.examples .k-btn')].map((b) => b.textContent), document.querySelectorAll('.chat-empty .mascot').length]",
    )
    r.ev(
        "side",
        "[[...document.querySelectorAll('.chat-list .t')].map((e) => e.textContent), document.querySelector('.chat-list').getAttribute('aria-label')]",
    )
    r.do(click(".examples .k-btn"), wait(100))
    r.ev("filled", "[document.getElementById('chat-input').value, document.activeElement.id]")
    r.js(
        "window.__r['/api/chat'] = {...window.__r['/api/chat'], chats: [], missing: ['embed', 'llm'], llm_error: 'No runner is up.'}"
    )
    r.do(TO_STATUS, wait(300), TO_CHAT, wait(500))
    r.ev("none", "document.querySelector('.chat-past .soft').textContent")
    r.ev(
        "miss",
        "[document.querySelector('.chat-missing > p').textContent, [...document.querySelectorAll('.chat-missing .chat-miss')].map((x) => [x.querySelector('strong').textContent, x.querySelector('.soft').textContent, x.querySelector('button').textContent])]",
    )
    r.ev(
        "variants",
        "[...document.querySelectorAll('.chat-missing .chat-miss button')].map((b) => b.dataset.variant)",
    )
    r.ev(
        "works",
        "[...document.querySelectorAll('.chat-missing .chat-miss .soft.small')].map((p) => p.textContent)",
    )
    r.ev(
        "nocard",
        "[!!document.querySelector('.chat-past.k-tile'), !!document.querySelector('.chat-empty .chat-starters .examples')]",
    )
    r.ev(
        "data",
        "[document.querySelectorAll('.chat-empty p')[1].textContent, [...document.querySelectorAll('.examples .k-btn')].map((b) => b.textContent)]",
    )
    r.do(click(".chat-missing .chat-miss button"), wait(300))
    r.ev("setup", "[location.hash, document.querySelector('main h1').textContent]")
    g = r.go(tmp_path, url)
    assert (
        g["empty"][0] == "Ask about anything you've saved or browsed."
        and len(g["empty"][1]) == 4
        and g["empty"][2] == 0
    )
    assert g["side"] == [["Heaps", "Graphs <b>x</b>"], "Past chats"]
    assert g["filled"] == ["What did I decide about the payments retry?", "chat-input"]
    assert g["none"] == "No chats yet. Ask something to start one."
    assert g["miss"][0] == "The local model is not used: No runner is up."
    assert g["miss"][1] == [
        ["Find matching notes", "search model not downloaded", "Set up the search model"],
        ["Write answers", "local model not running", "Set up a local model"],
    ]
    assert g["variants"] == ["primary", "secondary"]  # the first missing step is the one lit button
    assert (
        "Without it" in g["works"][0] and "Without it" in g["works"][1]
    )  # what still works without each
    assert g["nocard"] == [
        False,
        True,
    ]  # no chats: a quiet line, not an empty card; the starters sit in a card
    assert (
        g["data"][0]
        == "Until then, Chat can still answer questions like these from what Keepfold already has:"
    )
    assert g["data"][1] == DATA_EXAMPLES
    assert g["setup"] == ["#settings/setup", "Setup"]


@SLOW
@GROUP
def test_the_fact_pills_are_soft_and_the_note_button_starts_a_hash_at_the_caret(tmp_path, url):
    r = Run()
    r.ev(
        "pill",
        "(() => { const s = getComputedStyle(document.getElementById('chat-model-pill')); return [s.boxShadow, s.cursor]; })()",
    )  # a fact, not a button: no ring, no pointer
    r.ev("label", "document.getElementById('chat-ref').getAttribute('aria-label')")
    r.js("window.__type('look at'); 0")
    r.do(click("#chat-ref"), wait(300))
    r.ev("hash", "[document.getElementById('chat-input').value, document.activeElement.id]")
    g = r.go(tmp_path, url)
    assert g["pill"] == ["none", "auto"] and g["label"] == "Reference a note"
    assert g["hash"] == ["look at #", "chat-input"]  # a space first, the box keeps the cursor


@SLOW
@GROUP
def test_chat_without_a_notes_folder_says_so_with_open_setup(tmp_path, url):
    r = Run()
    r.js("window.__r['/api/chat'] = {vault: false}")
    r.do(
        TO_STATUS,
        wait(300),
        TO_CHAT,
        until("!!document.querySelector('.chat-missing strong')"),
    )
    r.ev(
        "board",
        "[document.querySelector('.chat-missing strong').textContent, document.querySelector('.chat-missing .soft').textContent, document.querySelector('.chat-missing button').textContent, !!document.getElementById('chat-input')]",
    )
    r.do(click(".chat-missing button"), wait(300))
    r.ev("hash", "location.hash")
    g = r.go(tmp_path, url)
    assert (
        g["board"] == ["No notes folder yet", "Set one up first.", "Open Setup", False]
        and g["hash"] == "#settings/setup"
    )


# ---- thinking, streaming, stopped, failed ----


@SLOW
@GROUP
def test_thinking_counts_the_seconds_until_the_first_text_then_a_caret_streams(tmp_path, url):
    r = Run()
    r.js("window.__type('why is the sky blue?'); document.getElementById('chat-send').click(); 0")
    r.until("!!window.__stream")
    r.ev(
        "sending",
        "[document.querySelector('.thinking').textContent, "
        + "document.getElementById('chat-log').getAttribute('aria-busy'), window.__send(), document.getElementById('chat-send').getAttribute('aria-label'), "
        + INPUT
        + ".value]",
    )
    r.ev(
        "sound_busy", "document.getElementById('chat-send').dataset.sound"
    )  # Stop is a skip, not a keep
    r.js("window.__stream.push({t: 'start', model: 'm'}, {t: 'step', s: 'Searching your pages'})")
    r.until("document.querySelector('.thinking').textContent.startsWith('Searching your pages')")
    r.ev("step", "document.querySelector('.thinking').textContent")
    r.js("window.__stream.push({t: 'think'})")
    r.until("document.querySelector('.thinking').textContent.startsWith('Thinking')")
    r.until(
        "/^Thinking… [1-9]\\d* s$/.test(document.querySelector('.thinking').textContent)", 6000
    )  # the count ticks once a second: wait for it to reach 1
    r.ev("tick", "document.querySelector('.thinking').textContent")
    r.js("window.__stream.push({t: 'tok', s: 'Because '}, {t: 'tok', s: 'of **light** [1].'})")
    r.until("!!document.querySelector('.caret')")
    r.ev(
        "text",
        "[!!document.querySelector('.thinking'), "
        + "document.querySelector('.msg.bot .md').textContent, !!document.querySelector('.msg.bot strong'), document.querySelectorAll('.msg.bot .cite').length, document.querySelector('.caret').parentElement.tagName, getComputedStyle(document.querySelector('.caret')).animationName, document.querySelector('.msg.bot .msg-acts'), document.getElementById('chat-log').getAttribute('aria-busy')]",
    )
    r.js(
        "window.__stream.push({t: 'src', sources: [{n: 1, path: 'a.md', title: 'A', kind: 'note'}], certainty: 'exact'}, {t: 'done', seconds: 4.2, remembers: 0}); window.__stream.end()"
    )
    r.until("!document.querySelector('.caret')")
    r.do(wait(200))
    r.ev(
        "done",
        "[document.getElementById('chat-log').getAttribute('aria-busy'), document.querySelector('.msg.bot .who').textContent, window.__send(), !!document.querySelector('.msg-acts button'), document.querySelectorAll('.msg.bot .src-pill').length, "
        + "document.activeElement.id]",
    )
    r.ev("sound_done", "document.getElementById('chat-send').dataset.sound")
    g = r.go(tmp_path, url)
    assert g["sound_busy"] == "skip" and g["sound_done"] == "keep"
    assert g["sending"][0].startswith("Sending your question… ") and g["sending"][0].endswith(" s")
    assert g["sending"][1:] == [
        "true",
        "Stop",
        "Stop the answer",
        "",
    ]  # the question left the box
    assert re.fullmatch(r"Searching your pages… \d+ s", g["step"]) and re.fullmatch(
        r"Thinking… [1-9]\d* s", g["tick"]
    )
    assert g["text"][0] is False  # the first text replaces the thinking line
    assert g["text"][1] == "Because of light 1." and g["text"][2] is True and g["text"][3] == 1
    assert (
        g["text"][4] == "P"
        and g["text"][5] == "chat-caret"
        and g["text"][6] is None
        and g["text"][7] == "true"
    )
    assert g["done"] == ["false", "Keepfold" + "m" + "4 s", "Send", True, 1, "chat-input"]


@SLOW
@GROUP
def test_the_caret_is_steady_and_nothing_runs_under_reduced_motion(tmp_path, url):
    r = Run()
    r.js("window.__ask('q', [{t: 'start', model: 'm'}, {t: 'tok', s: 'Half an answer'}], true)")
    r.until("!!document.querySelector('.caret')")
    r.ev("caret", "getComputedStyle(document.querySelector('.caret')).animationName")
    r.js(
        "window.__stream.push({t: 'src', sources: [{n: 1, path: 'a.md', title: 'A', kind: 'note'}]}, {t: 'done', seconds: 1}); window.__stream.end()"
    )
    r.do(wait(400))
    r.js(
        "window.__ask('q2', [{t: 'start', model: 'm'}, {t: 'tok', s: 'See [1].'}, {t: 'src', sources: [{n: 1, path: 'a.md', title: 'A', kind: 'note'}], certainty: 'exact'}, {t: 'done', seconds: 1}])"
    )
    r.do(wait(500), click(".msg.bot:last-of-type .cite"), wait(600))
    r.ev("passage", "!!document.querySelector('.passage')")
    r.ev("anims", "document.getAnimations().length")
    g = r.go(tmp_path, url, reduced=True)
    assert g["caret"] == "none" and g["passage"] is True and g["anims"] == 0


@SLOW
@GROUP
def test_a_stopped_answer_says_so_and_esc_in_the_picker_does_not_stop_it(tmp_path, url):
    r = Run()
    r.js("window.__type('long one'); document.getElementById('chat-send').click(); 0")
    r.until("!!window.__stream")
    r.js(
        "window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Part one '}); window.__r['/api/chat/pages'] = {pages: [{id: 'p1', title: 'Page one', kind: 'note'}]}; window.__type('#pa')"
    )
    r.until("document.getElementById('chat-input').getAttribute('aria-expanded') === 'true'")
    r.do(key("Escape", "Escape", 27), wait(150))
    r.ev(
        "picker",
        "[document.getElementById('chat-input').getAttribute('aria-expanded'), window.__stream.aborted, window.__send(), "
        + INPUT
        + ".value]",
    )
    r.do(key("Escape", "Escape", 27), wait(300))
    r.ev(
        "stopped",
        "[window.__stream.aborted, window.__send(), document.querySelector('.stopped').textContent.trim(), document.querySelector('.msg.bot .md').textContent, document.activeElement.id, document.getElementById('chat-log').getAttribute('aria-busy')]",
    )
    g = r.go(tmp_path, url)
    assert g["picker"] == ["false", False, "Stop", "#pa"]
    assert g["stopped"] == [
        True,
        "Send",
        "Stopped before the end.",
        "Part one",
        "chat-input",
        "false",
    ]


@SLOW
@GROUP
def test_a_failed_answer_is_the_no_answer_board_and_the_question_goes_back_in_the_box(
    tmp_path, url
):
    r = Run()
    boards = (
        "[document.querySelector('.chat-fail .fail-t').textContent.trim(), document.querySelector('.chat-fail .soft').textContent, document.querySelectorAll('.msg.you').length, "
        + INPUT
        + ".value, window.__send(), !!document.querySelector('.chat-fail .fail-t svg')]"
    )
    r.js(
        "window.__fail = {status: 500, json: {error: 'The model fell over.'}}; window.__ask('first', [])"
    )
    r.do(wait(400))
    r.ev("app", boards)
    r.js("window.__fail = null; window.__netfail = true; window.__ask('second', [])")
    r.do(wait(400))
    r.ev("net", boards)
    r.js(
        "window.__netfail = false; window.__ask('third', [{t: 'err', code: 'not_set_up', message: 'The search model is not downloaded.'}])"
    )
    r.do(wait(400))
    r.ev(
        "setup",
        "[document.querySelector('.chat-missing > p').textContent, [...document.querySelectorAll('.chat-missing strong')].map((e) => e.textContent), document.querySelectorAll('.msg.you').length, "
        + INPUT
        + ".value]",
    )
    r.js(
        "window.__ask('fourth', [{t: 'err', code: 'no_local_model', message: 'No local model is running.'}])"
    )
    r.do(wait(400))
    r.ev(
        "llm",
        "[[...document.querySelectorAll('.chat-missing strong')].map((e) => e.textContent), "
        + INPUT
        + ".value]",
    )
    r.js("window.__ask('fifth', [{t: 'err', code: 'other', message: 'The answer broke off.'}])")
    r.do(wait(400))
    r.ev(
        "other",
        "[document.querySelector('.chat-fail .soft').textContent, document.querySelectorAll('.msg.you').length, "
        + INPUT
        + ".value, [...document.querySelectorAll('.msg.you')].pop().textContent]",
    )
    g = r.go(tmp_path, url)
    assert g["app"] == [
        "No answer",
        "The model fell over.",
        0,
        "first",
        "Send",
        True,
    ]  # the question went back
    assert g["net"][:5] == ["No answer", "The app is not answering.", 0, "second", "Send"]
    assert g["setup"] == [
        "The search model is not downloaded.",
        ["Find matching notes"],
        0,
        "third",
    ]
    assert g["llm"] == [["Write answers"], "fourth"]
    assert g["other"][:3] == ["The answer broke off.", 1, ""] and g["other"][3].endswith(
        "fifth"
    )  # kept: the server has it


# ---- the answer: citations, the passage, the facts ----


@SLOW
@GROUP
def test_a_citation_opens_its_passage_as_text_and_folds_again_and_a_locked_one_offers_unlock(
    tmp_path, url
):
    r = Run()
    r.do(click(".chat-open"), until("!!document.querySelector('.msg.bot')"))
    r.ev(
        "cite",
        "[document.querySelector('.cite').getAttribute('aria-label'), document.querySelector('.cite').getAttribute('aria-pressed'), document.querySelector('.src-pill').textContent, document.querySelector('.src-pill').getAttribute('aria-pressed')]",
    )
    r.do(click(".cite"), until("!!document.querySelector('.passage .pv-text')"))
    r.ev(
        "open",
        "(() => { const p = document.querySelector('.passage'); return [p.getAttribute('role'), p.getAttribute('aria-label'), p.querySelector('.pv-where').textContent, p.querySelector('.pv-text').textContent, p.querySelectorAll('img, i, a').length, [...p.querySelectorAll('button')].map((b) => b.textContent), document.querySelector('.cite').getAttribute('aria-pressed'), document.querySelector('.src-pill').getAttribute('aria-pressed'), getComputedStyle(p).borderRadius, window.__log.filter((c) => c.u.startsWith('/api/chat/passage')).map((c) => c.u)]; })()",
    )
    r.do(click(".cite"), wait(200))
    r.ev(
        "folded",
        "[!!document.querySelector('.passage'), document.querySelector('.cite').getAttribute('aria-pressed')]",
    )
    r.do(
        click(".src-pill"),
        until("!!document.querySelector('.passage .pv-text')"),
        click(".passage .msg-acts button"),
        wait(200),
    )
    r.ev("obsidian", LOGCALLS % "/api/open")
    r.js(
        "window.__r['/api/chat/passage'] = {path: 'me/p.md', title: 'Private page', kind: 'note', text: '', locked: true}"
    )
    r.do(
        click(".passage .msg-acts button:last-child"),
        wait(100),
        click(".src-pill"),
        until("!!document.querySelector('.passage .msg-acts')"),
        wait(200),
    )
    r.ev("locked", "[...document.querySelectorAll('.passage button')].map((b) => b.textContent)")
    r.do(click(".passage .msg-acts button"), wait(300))
    r.ev("unlock", "[" + TOAST + ", " + LOGCALLS % "/api/home/unlock" + "]")
    g = r.go(tmp_path, url)
    assert g["cite"] == ["Source 1", "false", "1Heapnote", "false"]
    o = g["open"]
    assert o[:2] == ["region", "Passage 1"] and "Basics" in o[2] and o[2].startswith("note")
    assert (
        o[3] == "A heap keeps the smallest on top. <img src=x>" and o[4] == 0
    )  # text, never markup
    assert (
        o[5] == ["Open the page in Obsidian", "Close"]
        and o[6] == "true"
        and o[7] == "true"
        and o[8] == "14px"
    )
    assert o[9] == ["/api/chat/passage?path=notes%2Fheap.md&at=0&len=10"]
    assert g["folded"] == [False, "false"]
    assert g["obsidian"] == [{"what": "page", "path": "notes/heap.md"}]
    assert g["locked"] == ["Unlock Private", "Close"]
    assert g["unlock"] == ["Private items stay hidden.", [{}]]


@SLOW
@GROUP
def test_the_facts_box_says_what_keepfold_counted_without_middle_dots(tmp_path, url):
    facts = {
        "kind": "count",
        "total": 1234,
        "focus": "notes",
        "period": ["2026-11-01", "2026-11-30"],
        "query": "heaps",
        "sources": {"notes": 1000, "chats": 234},
        "coverage": {"read": 40, "matched": 1234, "off": ["private"]},
    }
    r = Run()
    r.js(
        f"window.__ask('how many?', [{{t: 'start', model: 'Keepfold'}}, {{t: 'facts', facts: {json.dumps(facts)}}}, {{t: 'tok', s: 'You have many.'}}, {{t: 'done', seconds: 1}}])"
    )
    r.ev(
        "facts",
        "(() => { const f = document.querySelector('.facts'); return [f.getAttribute('role'), f.getAttribute('aria-label'), f.querySelector('.fx-ttl').textContent, f.querySelector('.fx-top').textContent, f.querySelector('.fx-head').textContent, f.querySelector('.fx-src').textContent, f.querySelector('.fx-cov').textContent, document.querySelector('.msg.bot .who').textContent]; })()",
    )
    r.ev("dots", "document.querySelector('.chat').textContent.includes('\\u00b7')")
    g = r.go(tmp_path, url)
    assert g["facts"][:3] == ["group", "Facts computed by Keepfold", "Computed from your data"]
    assert g["facts"][3] == "Computed from your data2026-11-01 to 2026-11-30“heaps”"
    assert g["facts"][4] == "1,234notes" and g["facts"][5] == "notes1,000chats234"
    assert g["facts"][6] == "Counted all 1,234 matches in 40 items read. Switched off: private"
    assert g["facts"][7] == "Keepfoldfrom your data1 s" and g["dots"] is False


# ---- the evidence line and the model-off line (ported) ----


@SLOW
@GROUP
def test_chat_evidence_line_says_certainty_horizon_and_what_replaced_what(tmp_path, url):
    src = {"n": 1, "path": "me/new.md", "title": "New job", "kind": "note", "at": 0, "len": 10}
    hz = {"first": "2024-01", "last": "2026-11"}
    done = {"t": "done", "seconds": 1}
    clash = [
        {
            "old": {"path": "me/old.md", "title": "Old job", "day": "2026-01-05"},
            "new": {"path": "me/new.md", "title": "New job", "day": "2026-03-12"},
        }
    ]

    def ask(q, *events):
        return (
            f"await window.__ask({json.dumps(q)}, [{{t: 'start', model: 'm'}}, {{t: 'tok', s: 'An answer [1].'}}, "
            + ", ".join(json.dumps(e) for e in events)
            + "]);"
        )

    lines = "[...(" + BOT + ").querySelectorAll('.chat-evidence')].map((p) => p.textContent)"
    r = Run()
    for name, evs in [
        ("exact", [{"t": "src", "sources": [src], "certainty": "exact", "horizon": hz}, done]),
        (
            "grounded",
            [
                {
                    "t": "src",
                    "sources": [
                        src,
                        {**src, "n": 2, "path": "me/b.md"},
                        {**src, "n": 3, "path": "me/c.md"},
                    ],
                    "certainty": "grounded",
                },
                done,
            ],
        ),
        ("thin", [{"t": "src", "sources": [src], "certainty": "thin", "horizon": hz}, done]),
        (
            "none",
            [{"t": "src", "sources": [], "searched": [], "certainty": "none", "horizon": hz}, done],
        ),
        ("nohz", [{"t": "src", "sources": [], "searched": [], "certainty": "none"}, done]),
        ("old", [{"t": "src", "sources": [src]}, done]),
        (
            "conflict",
            [{"t": "src", "sources": [src], "certainty": "grounded", "conflicts": clash}, done],
        ),
    ]:
        r.js("(async () => { " + ask(name, *evs) + " })()")
        r.do(wait(450))
        r.ev(name, lines)
        if name == "thin":
            r.ev("thinStrong", "(" + BOT + ").querySelector('.chat-evidence strong').textContent")
    r.ev(
        "conflictBtns",
        "[...(" + BOT + ").querySelectorAll('.chat-conflict button')].map((b) => b.textContent)",
    )
    r.ev(
        "onlyButtons",
        "[...("
        + BOT
        + ").querySelector('.chat-conflict').querySelectorAll('*')].every((n) => n.tagName === 'BUTTON')",
    )
    r.do(click(".msg.bot:last-of-type .chat-conflict button"), wait(300))
    r.ev(
        "openedNew",
        "[window.__log.filter((c) => c.u.startsWith('/api/chat/passage')).map((c) => c.u), ("
        + BOT
        + ").querySelector('.src-pill').getAttribute('aria-pressed'), ("
        + BOT
        + ").querySelector('.chat-conflict button').getAttribute('aria-pressed')]",
    )
    r.do(click(".msg.bot:last-of-type .chat-conflict button:nth-of-type(2)"), wait(300))
    r.ev(
        "openedOld",
        "window.__log.filter((c) => c.u.startsWith('/api/chat/passage')).map((c) => c.u).slice(-1)",
    )
    # a saved answer shows it again; a stopped one shows nothing
    r.js(
        "window.__r['/api/chat/get?id=c1'] = {id: 'c1', remembers: 0, messages: [{role: 'user', text: 'jobs?'}, "
        "{role: 'assistant', text: 'He changed jobs [1].', model: 'm', sources: ["
        + json.dumps(src)
        + "], certainty: 'thin', horizon: "
        + json.dumps(hz)
        + ", conflicts: "
        + json.dumps(clash)
        + "}, "
        "{role: 'user', text: 'and?'}, {role: 'assistant', text: 'Half an ans', model: 'm', stopped: true, certainty: 'thin'}]}"
    )
    r.do(
        click(".chat-item:first-child .chat-open"),
        until("document.querySelectorAll('.msg.bot').length === 2"),
    )
    r.ev(
        "saved",
        "[...document.querySelectorAll('.msg.bot')[0].querySelectorAll('.chat-evidence')].map((p) => p.textContent)",
    )
    r.ev(
        "stopped",
        "[...document.querySelectorAll('.msg.bot')[1].querySelectorAll('.chat-evidence')].map((p) => p.textContent)",
    )
    g = r.go(tmp_path, url, limit=150)
    assert g["exact"] == ["Exact: counted or quoted from your pages"]  # no horizon when exact
    assert g["grounded"] == ["From 3 of your pages"]
    assert (
        g["thin"] == ["Thin: check the sources Your data covers Jan 2024 to Nov 2026"]
        and g["thinStrong"] == "Thin"
    )
    assert g["none"] == ["Nothing on record Your data covers Jan 2024 to Nov 2026"] and g[
        "nohz"
    ] == ["Nothing on record"]
    assert g["old"] == []  # an answer saved before the rail: no line
    assert g["conflict"] == [
        "From 1 of your pages",
        "Changed: New job (12 Mar 2026) replaces Old job (5 Jan 2026)",
    ]
    assert g["conflictBtns"] == ["New job", "Old job"] and g["onlyButtons"] is True
    assert g["openedNew"] == [["/api/chat/passage?path=me%2Fnew.md&at=0&len=10"], "true", "true"]
    assert g["openedOld"] == ["/api/chat/passage?path=me%2Fold.md&at=0&len=0"]
    assert g["stopped"] == []
    assert g["saved"] == [
        "Thin: check the sources Your data covers Jan 2024 to Nov 2026",
        "Changed: New job (12 Mar 2026) replaces Old job (5 Jan 2026)",
    ]


@SLOW
@GROUP
def test_chat_says_when_no_local_model_wrote_the_answer_with_one_action(tmp_path, url):
    def ask(q, off):
        o = ("model_off: " + json.dumps(off) + ", ") if off else ""
        return f"window.__ask({json.dumps(q)}, [{{t: 'start', model: 'Keepfold'}}, {{t: 'tok', s: 'Your day.'}}, {{t: 'src', sources: [], certainty: 'exact', {o}}}, {{t: 'done', seconds: 1}}])"

    line = (
        "(() => { const p = ("
        + BOT
        + ").querySelector('.off'); return p ? [p.textContent, [...p.querySelectorAll('button')].map((x) => x.textContent)] : null; })()"
    )
    r = Run()
    r.js(ask("a", {"say": "The local model is off.", "act": "on"}))
    r.do(wait(400))
    r.ev("on", line)
    r.do(click(".msg.bot:last-of-type .off button"), wait(300))
    r.ev("llm", "[location.hash, document.querySelector('main h1').textContent]")
    r.do(TO_CHAT, wait(400))
    r.js(ask("b", {"say": "LM Studio is not running.", "act": "lms", "model": "qwen3.5-2b"}))
    r.do(wait(400))
    r.ev("lms", line)
    r.do(click(".msg.bot:last-of-type .off button"), wait(300))
    r.ev("posts", LOGCALLS % "/api/llm/load")
    r.js(ask("c", {"say": "<b>The local model</b> is not running."}))
    r.do(wait(400))
    r.ev("plain", line)
    r.js(ask("d", None))
    r.do(wait(400))
    r.ev("none", line)
    g = r.go(tmp_path, url, limit=150)
    assert g["on"] == ["The local model is off. Turn on", ["Turn on"]] and g["llm"] == [
        "#settings/llm",
        "Local model",
    ]
    assert g["lms"] == ["LM Studio is not running. Start LM Studio", ["Start LM Studio"]]
    assert g["posts"] == [{"model": "qwen3.5-2b"}]
    assert g["plain"] == ["<b>The local model</b> is not running. ", []]
    assert g["none"] is None


# ---- files: attach, drop, the lines ----


@SLOW
@GROUP
def test_chat_attaches_a_file_shows_its_line_saves_removes_and_names_it_in_sources(tmp_path, url):
    r = Run()
    box = "document.getElementById('chat-files').textContent"
    r.ev(
        "crow",
        "[...document.querySelector('.crow').children].map((c) => c.tagName + ':' + (c.id || c.getAttribute('aria-label')))",
    )
    r.ev(
        "pick",
        "(() => { const p = document.getElementById('chat-file'); return [p.getAttribute('type'), p.getAttribute('accept'), p.hasAttribute('hidden')]; })()",
    )
    r.js("window.__drop('a.exe', 1)")
    r.do(wait(100))
    r.ev("wrong", box)
    r.js("window.__pickFile('big.txt', 6 * 2 ** 20)")
    r.do(wait(100))
    r.ev("big", box)
    r.js("window.__pickFile('notes.pdf', 1000)")
    r.do(wait(100))
    r.ev("reading", box)
    r.until("!!document.querySelector('.chip-line')", 3000)
    r.ev(
        "xhr",
        "(() => { const x = window.__xhrs[0]; return [x.m, x.u, x.h['X-Keepfold-Name'], x.h['X-Keepfold-Token'] === sessionStorage.getItem('keepfold.key'), x.h['Content-Type'], x.size]; })()",
    )
    r.ev("attached", LOGCALLS % "/api/chat/attach")
    r.ev(
        "line",
        "(() => { const p = document.querySelector('.chip-line'); return [p.querySelector('span').textContent, [...p.querySelectorAll('button')].map((b) => b.getAttribute('aria-label') || b.textContent)]; })()",
    )
    r.js(
        "window.__ask('what is it?', [{t: 'start', model: 'm'}, {t: 'tok', s: 'It is a heap [1].'}, {t: 'src', sources: [{n: 1, path: '', title: 'notes.pdf, page 3', kind: 'file'}]}, {t: 'done', seconds: 1}])"
    )
    r.do(wait(300))
    r.ev("sent", LOGCALLS % "/api/chat")
    r.ev(
        "chip",
        "(() => { const c = ("
        + BOT
        + ").querySelector('.src-pill'); return [c.tagName, c.textContent]; })()",
    )
    r.do(click(".msg.bot .src-pill"), wait(200))
    r.ev("passageGet", "window.__log.some((c) => c.u.startsWith('/api/chat/passage'))")
    r.do(click(".chip-line button"), wait(300))
    r.ev("save", LOGCALLS % "/api/chat/file/save")
    r.ev(
        "saved",
        "(() => { const p = document.querySelector('.chip-line'); return [p.textContent.trim(), [...p.querySelectorAll('button')].map((b) => b.getAttribute('aria-label') || b.textContent)]; })()",
    )
    r.do(click(".chip-line button[aria-label^='Remove']"), wait(300))
    r.ev("removed", "[" + LOGCALLS % "/api/chat/file/remove" + ", " + box + "]")
    g = r.go(tmp_path, url)
    assert g["crow"] == [
        "BUTTON:Attach a file",
        "BUTTON:chat-ref",
        "TEXTAREA:chat-input",
        "SPAN:null",
        "BUTTON:chat-send",
        "INPUT:chat-file",
        "UL:chat-pk",
    ]
    assert g["pick"] == ["file", ".pdf,.docx,.txt,.md", True]
    assert g["wrong"] == "Attach a .pdf, .docx, .txt or .md file."
    assert g["big"] == "This file is over 5 MB, the most Keepfold reads from one .txt file."
    assert g["reading"] == "Reading notes.pdf…"
    assert g["xhr"] == [
        "POST",
        "/api/import/upload",
        "notes.pdf",
        True,
        "application/octet-stream",
        1000,
    ]
    assert g["attached"] == [{"upload": "u1", "name": "notes.pdf"}]
    assert g["line"] == ["notes.pdf, 12 pages", ["Save to your brain", "Remove notes.pdf"]]
    assert g["sent"] == [{"id": None, "text": "what is it?", "files": ["f1"]}]
    assert g["chip"] == ["SPAN", "1notes.pdf, page 3file"] and g["passageGet"] is False
    assert g["save"] == [{"id": "f1"}]
    assert g["saved"][0].startswith("notes.pdf, 12 pages Saved as Notes")
    assert g["saved"][1] == ["Open the page in Obsidian", "Remove notes.pdf"]
    assert g["removed"] == [[{"id": "f1"}], ""]


@SLOW
@GROUP
def test_a_file_over_the_log_shows_a_dashed_edge_and_drop_to_attach_and_a_stray_drop_never_navigates(
    tmp_path, url
):
    over = "window.__over = (t) => { const dt = window.__file('n.pdf', 5); document.querySelector('.chat-sheet').dispatchEvent(new DragEvent(t, {dataTransfer: dt, bubbles: true, cancelable: true, relatedTarget: t === 'dragleave' ? document.body : null})); return 0; };"
    sheet = "(() => { const s = document.querySelector('.chat-sheet'); const c = getComputedStyle(s); return [s.dataset.drop, c.outlineStyle, c.outlineWidth, (document.querySelector('.drop-line') || {}).textContent || null]; })()"
    r = Run()
    r.js(over + " window.__over('dragenter')")
    r.do(wait(100))
    r.ev("over", sheet)
    r.js("window.__over('dragleave')")
    r.do(wait(100))
    r.ev("left", sheet)
    r.ev(
        "guard",
        "(() => { const out = []; for (const t of ['dragover', 'drop']) { const e = new DragEvent(t, {bubbles: true, cancelable: true}); document.body.dispatchEvent(e); out.push(e.defaultPrevented); } return out; })()",
    )
    r.ev(
        "logOver",
        "(() => { const e = new DragEvent('dragover', {bubbles: true, cancelable: true}); document.getElementById('chat-log').dispatchEvent(e); return e.defaultPrevented; })()",
    )
    g = r.go(tmp_path, url)
    assert g["over"] == ["true", "dashed", "2px", "Drop to attach"]
    assert g["left"][0] == "false" and g["left"][3] is None
    assert g["guard"] == [True, True] and g["logOver"] is True  # the window-level guard stays


# ---- the "#" picker (ported, both themes) ----

PICK_PAGES = {
    "pages": [
        {"id": "heap-sort", "title": "Heap <b>sort</b>", "kind": "concept"},
        {"id": "min-heap", "title": "Min heap", "kind": "note"},
        {"id": "heap-paper", "title": "Heaps, a paper", "kind": "resource"},
        {"id": "heap-four", "title": "Heap four", "kind": "note"},
    ]
}


@SLOW
@GROUP
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_hash_lists_pages_and_picks_them_into_the_message(tmp_path, url, scheme):
    """UX-B: "#" at the start or after a space opens the listbox over the message box (the ARIA combobox
    attributes on the textarea); arrows move, Enter, Tab or a click pick and never send, Esc closes for
    that "#"; a picked page is a line like an attached file's with Remove; at most 3 ("Up to 3 pages");
    the send carries their ids and clears the lines. Text only, in both themes."""
    state = "(() => { const t = document.getElementById('chat-input'), l = document.getElementById('chat-pk'); return {expanded: t.getAttribute('aria-expanded'), active: t.getAttribute('aria-activedescendant'), rows: [...l.querySelectorAll('li')].map((li) => [li.getAttribute('role'), li.id, li.getAttribute('aria-selected'), [...li.children].map((c) => c.textContent)])}; })()"
    chips = "[...document.querySelectorAll('#chat-files .chip-line')].map((p) => [p.querySelector('span').textContent, p.querySelector('button').getAttribute('aria-label')])"
    posts = LOGCALLS % "/api/chat"
    pages_calls = "window.__log.filter((c) => c.u.startsWith('/api/chat/pages')).map((c) => c.u)"

    opened = (
        INPUT + ".getAttribute('aria-expanded') === 'true'"
    )  # the 120 ms debounce and the fetch are done
    shut = INPUT + ".getAttribute('aria-expanded') === 'false'"

    def typ(v, until_js=None):
        """Type, then wait for what the next step needs; a fixed 350 ms only where nothing may happen."""
        step = {"op": "eval", "js": f"window.__type({json.dumps(v)})", "skip": True}
        return [step, until(until_js, 8000) if until_js else wait(350)]

    def chips_n(n):
        return until(f"document.querySelectorAll('#chat-files .chip-line').length === {n}", 8000)

    r = Run()
    r.js("window.__r['/api/chat/pages'] = " + json.dumps(PICK_PAGES))
    r.ev(
        "theme",
        "[matchMedia('(prefers-color-scheme: dark)').matches, getComputedStyle(document.body).backgroundColor]",
    )
    r.ev(
        "closed",
        "["
        + INPUT
        + ".getAttribute('aria-controls'), document.getElementById('chat-pk').getAttribute('role'), "
        + state
        + ", "
        + INPUT
        + ".getAttribute('role')]",
    )
    r.do(*typ("c#"))  # in a word: nothing opens, nothing is asked (waits the full debounce)
    r.ev("inWord", "[" + INPUT + ".getAttribute('aria-expanded'), " + pages_calls + ".length]")
    r.do(*typ("see #He", opened))
    r.ev("asked", pages_calls)
    r.ev("open", state)
    r.do(key("ArrowDown", "ArrowDown", 40))
    r.ev("down", state)
    r.do(key("ArrowUp", "ArrowUp", 38), key("ArrowUp", "ArrowUp", 38))
    r.ev("wrap", state + ".active")
    r.do(
        key("ArrowDown", "ArrowDown", 40),
        key("ArrowDown", "ArrowDown", 40),
        key("Enter", "Enter", 13),
        chips_n(1),
        until(shut, 8000),
    )  # picks the second row; never sends
    r.ev(
        "picked",
        "["
        + INPUT
        + ".value, "
        + chips
        + ", "
        + INPUT
        + ".getAttribute('aria-expanded'), "
        + posts
        + ".length]",
    )
    r.do(*typ("#mi", opened))
    r.do(key("Escape", "Escape", 27), until(shut, 8000))
    r.ev("esc", "[" + INPUT + ".value, " + INPUT + ".getAttribute('aria-expanded')]")
    r.do(*typ("#min"))  # Esc closed this "#": nothing may reopen it (waits the full debounce)
    r.ev("stillShut", INPUT + ".getAttribute('aria-expanded')")
    r.do(*typ("x #a", opened))
    r.do(key("Tab", "Tab", 9), chips_n(2), until(shut, 8000))
    r.do(*typ("#b", opened))
    r.js("document.querySelectorAll('#chat-pk li')[2].click()")
    r.do(chips_n(3), until(shut, 8000), *typ("#c", opened))
    # row 0 is a page already picked: Enter takes nothing and closes the list (the toast comes at the fourth, below)
    r.do(key("Enter", "Enter", 13), until(shut, 8000))
    r.ev("three", "[" + chips + ".map((c) => c[0]), " + TOAST + "]")
    r.do(*typ("#d", opened))
    r.do(
        key("ArrowDown", "ArrowDown", 40),
        key("ArrowDown", "ArrowDown", 40),
        key("ArrowDown", "ArrowDown", 40),
        key("Enter", "Enter", 13),
        until(shut, 8000),
    )  # a 4th: refused, said, the text stays
    r.ev("fourth", "[" + chips + ".length, " + TOAST + ", " + INPUT + ".value]")
    r.do(click("#chat-files button[aria-label='Remove Heap <b>sort</b>']"), wait(100))
    r.ev("removed", chips + ".map((c) => c[0])")
    r.js("window.__type('what do they say?')")
    r.do(key("Enter", "Enter", 13), until("!!window.__stream"), wait(150))
    r.ev("sent", posts)
    r.ev("after", chips)
    g = r.go(tmp_path, url, scheme=scheme, limit=150)
    assert g["theme"][0] is (scheme == "dark")
    assert (
        g["closed"][:2] == ["chat-pk", "listbox"]
        and g["closed"][2] == {"expanded": "false", "active": None, "rows": []}
        and g["closed"][3] == "combobox"
    )
    assert g["inWord"] == ["false", 0]
    assert g["asked"] == ["/api/chat/pages?q=He"]
    rows = [
        ["option", "chat-pk-0", "true", ["Heap <b>sort</b>", "concept"]],
        ["option", "chat-pk-1", "false", ["Min heap", "note"]],
        ["option", "chat-pk-2", "false", ["Heaps, a paper", "resource"]],
        ["option", "chat-pk-3", "false", ["Heap four", "note"]],
    ]
    assert g["open"] == {"expanded": "true", "active": "chat-pk-0", "rows": rows}
    assert g["down"]["active"] == "chat-pk-1" and g["down"]["rows"][1][2] == "true"
    assert g["wrap"] == "chat-pk-3"
    assert g["picked"] == ["see ", [["Min heap", "Remove Min heap"]], "false", 0]
    assert g["esc"] == ["#mi", "false"] and g["stillShut"] == "false"
    assert g["three"][0] == ["Min heap", "Heap <b>sort</b>", "Heaps, a paper"]
    assert g["fourth"] == [3, "Up to 3 pages", "#d"]
    assert g["removed"] == ["Min heap", "Heaps, a paper"]
    assert g["sent"] == [
        {"id": None, "text": "what do they say?", "pages": ["min-heap", "heap-paper"]}
    ]
    assert g["after"] == []


# ---- the composer: keys, the guard, the box ----


@SLOW
@GROUP
def test_enter_sends_shift_enter_and_composing_do_not_an_empty_box_asks_and_the_box_grows(
    tmp_path, url
):
    keydown = "(init) => { const t = document.getElementById('chat-input'); const e = new KeyboardEvent('keydown', Object.assign({bubbles: true, cancelable: true, key: 'Enter'}, init)); t.dispatchEvent(e); return e.defaultPrevented; }"
    r = Run()
    r.do({"op": "eval", "js": FOCUS, "skip": True}, key("Enter", "Enter", 13), wait(150))
    r.ev("empty", "[" + TOAST + ", window.__n]")
    r.js("window.__type('one line')")
    r.ev("h1", INPUT + ".getBoundingClientRect().height")
    r.js("window.__type('a\\nb\\nc')")
    r.ev("h3", INPUT + ".getBoundingClientRect().height")
    r.js("window.__type(Array(12).fill('line').join('\\n'))")
    r.ev(
        "h12",
        "["
        + INPUT
        + ".getBoundingClientRect().height, getComputedStyle("
        + INPUT
        + ").overflowY, "
        + INPUT
        + ".rows]",
    )
    r.ev("shift", "[(" + keydown + ")({shiftKey: true}), window.__n]")
    r.ev("ime", "[(" + keydown + ")({isComposing: true}), window.__n]")
    r.ev("plain", "[(" + keydown + ")({}), window.__n]")
    g = r.go(tmp_path, url)
    assert g["empty"] == ["Type a message first.", 0]
    assert g["h1"] < g["h3"] < g["h12"][0] and g["h12"][1] == "auto" and g["h12"][2] == 6
    assert g["shift"] == [False, 0] and g["ime"] == [False, 0] and g["plain"] == [True, 1]


@SLOW
@GROUP
def test_send_double_clicked_is_not_a_stop_a_stop_later_is(tmp_path, url):
    stopped = "document.getElementById('chat-log').textContent.includes('Stopped before the end.')"
    r = Run()
    r.js(
        "window.__type('q1'); const b = document.getElementById('chat-send'); b.click(); b.click()"
    )
    r.until("!!window.__stream")
    r.js("window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Hello'})")
    r.do(wait(100))
    r.ev(
        "double",
        "[window.__send(), " + stopped + ", " + LOGCALLS % "/api/chat" + ".length]",
    )
    r.do(wait(450), click("#chat-send"), wait(300))
    r.ev("later", "[window.__send(), " + stopped + "]")
    g = r.go(tmp_path, url)
    assert g["double"] == ["Stop", False, 1] and g["later"] == ["Send", True]


@SLOW
@GROUP
def test_the_page_follows_a_stream_only_at_the_end_new_text_jumps_esc_stops_copy_leaves_markers_out(
    tmp_path, url
):
    """D10-D13 (ported): follows the stream at the end; scrolled up, it stays and shows New text; the
    chip jumps; Esc stops; Copy leaves the [n] markers out; the box keeps focus."""
    y = "[Math.round(scrollY), Math.round(document.documentElement.scrollHeight - innerHeight)]"
    r = Run()
    r.js("document.querySelector('.ks-main').style.minHeight = '3000px'; window.scrollTo(0, 0)")
    r.js("window.__type('q1'); document.getElementById('chat-send').click()")
    r.until("!!window.__stream")
    r.js("window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Hello'})")
    r.until(  # drawn, and the page has followed it to the end
        "document.getElementById('chat-log').textContent.includes('Hello') && scrollY >= document.documentElement.scrollHeight - innerHeight - 48"
    )
    r.ev(
        "streaming",
        "[window.__send(), " + y + ", !!document.querySelector('.new-text')]",
    )
    r.js("window.scrollTo(0, 400)")  # the reader scrolls up
    # two frames: the page has seen the scroll event before the next token comes
    r.until(
        "new Promise((d) => requestAnimationFrame(() => requestAnimationFrame(() => d(Math.round(scrollY) === 400))))"
    )
    r.js("window.__stream.push({t: 'tok', s: ' more [1]'})")
    r.until("!!document.querySelector('.new-text')")
    r.ev(
        "scrolledUp",
        "[Math.round(scrollY), !!document.querySelector('.new-text'), (document.querySelector('.new-text') || {textContent: ''}).textContent.trim()]",
    )
    r.do(click(".new-text"))
    r.until("!document.querySelector('.new-text')")
    r.ev("jumped", "[" + y + ", !!document.querySelector('.new-text')]")
    r.do({"op": "eval", "js": FOCUS, "skip": True}, key("Escape", "Escape", 27))
    r.until("document.getElementById('chat-log').textContent.includes('Stopped before the end.')")
    r.ev(
        "stopped",
        "[window.__send(), document.getElementById('chat-log').textContent.includes('Stopped before the end.'), document.activeElement.id]",
    )
    r.do(click(".msg.bot .msg-acts button"))
    r.until("window.__clip.length === 1")
    r.ev(
        "copied",
        "[window.__clip.slice(-1)[0], document.querySelector('.msg.bot .msg-acts button').textContent.trim(), document.getElementById('announce').textContent]",
    )
    r.js(
        "window.__ask('q2', [{t: 'start', model: 'm'}, {t: 'tok', s: 'A heap [1] is a tree [1, 2].'}, {t: 'src', sources: [{n: 1, path: 'a.md', title: 'A', kind: 'note'}]}, {t: 'done', seconds: 1}]); document.activeElement.blur()"
    )
    r.do(wait(500))
    r.js("document.querySelector('.msg.bot:last-of-type .msg-acts button').click()")
    r.until("window.__clip.length === 2")
    r.ev(
        "whole",
        "[window.__clip.slice(-1)[0], document.activeElement.id, window.__send()]",
    )
    g = r.go(tmp_path, url, limit=150)
    # "at the end" is the page's own: within 48 px (state.tsx atEnd). 100 to 250 ms after the token the document grows 4 px (measured: scrollHeight
    # 2156 to 2160, no element's height changed, no draw of the log; probably the job line's padding): the page follows on a draw, not on a
    # layout shift, so an exact end holds only until then. Following or not is a gap of ~2000 px here (the page is 3000 px tall)
    assert (
        g["streaming"][0] == "Stop"
        and g["streaming"][1][0] >= g["streaming"][1][1] - 48
        and g["streaming"][2] is False
    )
    assert g["scrolledUp"] == [400, True, "New text"]
    assert g["jumped"][0][0] >= g["jumped"][0][1] - 48 and g["jumped"][1] is False
    assert g["stopped"] == ["Send", True, "chat-input"]
    assert g["copied"][0] == "Hello more" and g["copied"][1] == "Copied"
    assert g["whole"][0] == "A heap is a tree." and g["whole"][2] == "Send"


# ---- past chats: open, the memory line, delete ----


@SLOW
@GROUP
def test_opening_a_past_chat_shows_it_marks_where_the_model_remembers_and_the_narrow_select_does_the_same(
    tmp_path, url
):
    r = Run()
    r.do(
        click(".chat-item:nth-child(2) .chat-open"),
        until("document.querySelectorAll('.msg').length === 4"),
    )
    r.ev(
        "open",
        "[[...document.querySelectorAll('.msg')].map((m) => m.className), document.querySelector('.chat-item.on .chat-open').getAttribute('aria-current'), document.activeElement.id, document.getElementById('chat-pick').value]",
    )
    r.ev(
        "mem",
        "(() => { const m = document.querySelector('.chat-mem'); return [m.textContent, m.previousElementSibling.textContent.includes('graphs?')]; })()",
    )
    r.ev("opts", "[...document.querySelectorAll('#chat-pick option')].map((o) => o.textContent)")
    r.do({"op": "viewport", "w": 600, "h": 800}, wait(300))
    r.ev(
        "narrow",
        "[getComputedStyle(document.querySelector('.chat-past')).display, getComputedStyle(document.getElementById('chat-pick')).display]",
    )
    r.js(
        "(() => { const s = document.getElementById('chat-pick'); s.value = 'c1'; s.dispatchEvent(new Event('change', {bubbles: true})); })()"
    )
    r.until("document.querySelectorAll('.msg').length === 2")
    r.ev(
        "viaSelect",
        "[document.getElementById('chat-pick').value, document.querySelector('.chat-mem')]",
    )
    r.js(
        "(() => { const s = document.getElementById('chat-pick'); s.value = ''; s.dispatchEvent(new Event('change', {bubbles: true})); })()"
    )
    r.until("!!document.querySelector('.chat-empty')")
    r.ev(
        "fresh",
        "[document.getElementById('chat-pick').value, !!document.querySelector('.chat-empty')]",
    )
    g = r.go(tmp_path, url)
    assert g["open"][1:] == ["true", "chat-input", "c2"]
    assert g["open"][0] == ["msg you", "msg bot", "msg you", "msg bot"]
    assert g["mem"] == ["The model remembers from here", True]
    assert g["opts"] == ["New chat", "Heaps, today", "Graphs <b>x</b>, 2 Jan 2020"]
    assert g["narrow"] == ["none", "block"]
    assert g["viaSelect"] == ["c1", None] and g["fresh"] == ["", True]


@SLOW
@GROUP
def test_deleting_a_chat_or_all_holds_to_confirm_posts_once_and_reloads(tmp_path, url):
    r = Run()
    r.ev(
        "del",
        "[...document.querySelectorAll('.chat-del')].map((b) => b.getAttribute('aria-label'))",
    )
    r.do(
        {"op": "move", "sel": ".chat-item:first-child"},
        until("getComputedStyle(document.querySelector('.chat-del')).opacity === '1'", 3000),
    )  # the hover fades the button in
    r.ev("visible", "getComputedStyle(document.querySelector('.chat-del')).opacity")
    r.do(click(".chat-del"), until(DIALOG_OPEN))
    r.ev(
        "dialog",
        "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, document.getElementById('confirm-ok').textContent.trim(), document.querySelector('.hold-hint').textContent, document.activeElement.id]",
    )
    r.do(click("#confirm-no"), wait(300))
    r.ev("cancelled", LOGCALLS % "/api/chat/delete")
    r.do(click(".chat-del"), until(DIALOG_OPEN))
    r.do({"op": "down", "sel": "#confirm-ok"}, wait(250), {"op": "up"}, wait(200))
    r.ev("early", [LOGCALLS % "/api/chat/delete", "!!document.querySelector('.dialog')"])
    r.do({"op": "down", "sel": "#confirm-ok"}, wait(900), {"op": "up"}, wait(500))
    r.ev(
        "deleted",
        "["
        + LOGCALLS % "/api/chat/delete"
        + ", !!document.querySelector('.dialog'), window.__log.filter((c) => c.u === '/api/chat').length]",
    )
    g = r.go(tmp_path, url)
    assert g["del"] == ["Delete chat: Heaps", "Delete chat: Graphs <b>x</b>"]
    assert g["visible"] == "1"
    assert g["dialog"][:2] == [
        "Delete this chat?",
        "“Heaps” is deleted from this computer. This cannot be undone.",
    ]
    assert g["dialog"][2:] == ["Delete", "Press and hold, or press Enter", "confirm-no"]
    assert g["cancelled"] == []
    assert g["early"] == [[], True]  # a short press does nothing
    assert g["deleted"] == [[{"id": "c1"}], False, 2]  # posted once, the section asked again


@SLOW
@GROUP
def test_delete_all_chats_holds_to_confirm_then_toasts_the_count_and_clears_the_log(tmp_path, url):
    r = Run()
    r.do(click(".chat-open"), until("!!document.querySelector('.msg')"))
    r.do(click("#chat-settings"), until("!!document.getElementById('chat-length')"))
    r.js(
        "[...document.querySelectorAll('.pop .k-btn')].find((b) => b.textContent.trim() === 'Delete all chats').click()"
    )
    r.do(until(DIALOG_OPEN))
    r.ev(
        "dialog",
        "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent]",
    )
    r.do({"op": "down", "sel": "#confirm-ok"}, wait(900), {"op": "up"}, wait(600))
    r.ev(
        "after",
        "["
        + LOGCALLS % "/api/chat/delete"
        + ", "
        + TOAST
        + ", document.querySelectorAll('.msg').length, !!document.querySelector('.chat-empty')]",
    )
    g = r.go(tmp_path, url)
    assert g["dialog"] == [
        "Delete all chats?",
        "Every saved chat is deleted from this computer. This cannot be undone.",
    ]
    assert g["after"] == [[{"all": True}], "Deleted 2 chats.", 0, True]


# ---- Chat settings: the popover ----


@SLOW
@GROUP
def test_chat_settings_is_a_popover_with_every_control_saved_once_on_change_with_the_saved_mark(
    tmp_path, url
):
    posts = LOGCALLS % "/api/chat/settings"
    saved = "[...document.querySelectorAll('.pop .saved')].map((s) => s.textContent.trim())"

    shown_opts = "[...document.querySelectorAll('[role=option]')].filter((o) => o.getClientRects().length)"  # Base UI keeps a closed popup's options in the DOM, unrendered

    def pick_option(
        trigger, label, n
    ):  # a Base UI select: open it, choose by its option, wait for the n-th post and for its popup to be gone
        return [
            click(trigger),
            until(f"{shown_opts}.some((o) => o.textContent.trim() === '{label}')"),
            {
                "op": "eval",
                "js": f"{shown_opts}.find((o) => o.textContent.trim() === '{label}').click()",
                "skip": True,
            },
            until(f"({posts}).length === {n} && {shown_opts}.length === 0"),
        ]

    r = Run()
    r.ev(
        "closed",
        "[document.getElementById('chat-settings').textContent.trim(), document.getElementById('chat-settings').getAttribute('aria-expanded'), !!document.querySelector('.pop')]",
    )
    r.do(click("#chat-settings"), until("!!document.getElementById('chat-length')"))
    r.ev(
        "labels",
        "[document.querySelector('.pop').getAttribute('role'), document.querySelector('.pop').getAttribute('aria-label'), [...document.querySelectorAll('.pop label, .pop .lbl')].map((l) => l.textContent.trim()), [...document.querySelectorAll('.pop .k-btn')].map((b) => b.textContent.trim()), document.getElementById('chat-length').textContent.trim(), document.getElementById('chat-k').textContent.trim()]",
    )
    r.do(*pick_option("#chat-length", "Short", 1), until(f"({saved}).length === 1"))
    r.ev("length", [posts, saved])
    r.do(
        {
            "op": "eval",
            "js": "document.querySelector('.pop input[type=range]').focus()",
            "skip": True,
        },
        key("ArrowRight", "ArrowRight", 39),
        until(f"({posts}).length === 2 && ({saved}).length === 1"),
    )
    r.ev("temp", [posts, saved])
    r.do(*pick_option("#chat-k", "4", 3))
    r.ev("k", [posts, saved])
    for i in range(1, 5):  # the visible control (Base UI keeps its own input hidden)
        r.do(
            click(f".pop fieldset label:nth-of-type({i}) .chat-cb"),
            until(f"({posts}).length === {3 + i}"),
        )
    r.do(
        click("#chat-keep-label .chat-cb"),
        until(
            f"({posts}).length === 8 && [...document.querySelectorAll('.pop [role=checkbox]')].every((c) => c.getAttribute('aria-checked') === 'false')"
        ),
    )  # the box is controlled: it flips when the answer lands, not when the post leaves
    r.ev(
        "boxes",
        [
            posts,
            "[...document.querySelectorAll('.pop [role=checkbox]')].map((c) => c.getAttribute('aria-checked'))",
        ],
    )
    r.ev(
        "legend",
        "[document.querySelector('.pop fieldset legend').textContent, [...document.querySelectorAll('.pop fieldset label')].map((l) => l.textContent.trim())]",
    )
    r.js(
        "const b = [...document.querySelectorAll('.pop .k-btn')].find((b) => b.textContent.trim() === 'Run Chat test'); b.click(); b.click()"
    )
    r.do(wait(400))
    r.ev("test", LOGCALLS % "/api/chat/eval")
    # a failure: an error toast, and no Saved mark
    r.do(wait(1700))  # the last Saved mark has gone
    r.js(
        "window.__r['/api/chat/settings'] = {status: 500, json: {error: 'boom /api/chat/settings'}}"
    )
    r.do(click("#chat-keep-label .chat-cb"), wait(400))
    r.ev(
        "fail",
        [
            TOAST,
            "document.querySelector('.toast').getAttribute('data-type')",
            "[...document.querySelectorAll('.pop .saved')].length",
        ],
    )
    r.do(
        key("Escape", "Escape", 27), until("!document.querySelector('.pop')")
    )  # the popup leaves after its exit transition (macOS CI still had it at 300 ms)
    r.ev(
        "esc",
        "[!!document.querySelector('.pop'), document.getElementById('chat-settings').getAttribute('aria-expanded')]",
    )
    g = r.go(tmp_path, url, limit=150)
    assert g["closed"] == ["Chat settings", "false", False]
    assert g["labels"][:2] == ["dialog", "Chat settings"]
    assert g["labels"][2] == [
        "Answer length",
        "Creativity",
        "Pages read per answer",
        "Search in",
        "Notes and mistakes",
        "Saved AI chats",
        "Browsing",
        "Private notes and browsing",
        "Keep chat history",
    ]
    assert g["labels"][3] == ["Delete all chats", "Run Chat test"] and g["labels"][4:] == [
        "Normal",
        "6",
    ]
    assert g["length"] == [[{"length": "short"}], ["Saved"]]
    assert g["temp"][0] == [{"length": "short"}, {"temperature": 0.6}] and g["temp"][1] == ["Saved"]
    assert g["k"][0][-1] == {"passages": 4}
    assert g["boxes"][0][3:] == [
        {"sources": {"notes": False}},
        {"sources": {"chats": False}},
        {"sources": {"browsing": False}},
        {"sources": {"private": False}},
        {"history": False},
    ]
    assert g["boxes"][1] == ["false"] * 5
    assert g["legend"][0] == "Search in"
    assert g["test"] == [{}]  # a double click posts once
    assert (
        g["fail"][0] == "boom /api/chat/settings" and g["fail"][1] == "error" and g["fail"][2] == 0
    )
    assert g["esc"] == [False, "false"]


@SLOW
@GROUP
def test_the_settings_popover_is_remembered_open_across_sections_and_the_chat_test_result_shows_in_it(
    tmp_path, url
):
    job = {
        "name": "Chat test",
        "section": "chat",
        "running": False,
        "seconds": 3,
        "error": None,
        "result": {
            "kind": "chat_eval",
            "result": "pass",
            "passed": 38,
            "ran": 40,
            "blocked": 0,
            "model": "qwen",
            "bar": 36,
            "total": 40,
            "manifest": "demo",
            "stopped": False,
            "queries": {"exact": 5},
            "misses": {"no_data": 1},
            "blockers": [],
            "failures": [{"id": "q1", "question": "Which?", "why": "no source", "answer": "none"}],
        },
    }
    r = Run()
    r.do(click("#chat-settings"), until("!!document.querySelector('.pop')"))
    r.do(
        TO_STATUS,
        wait(400),
        TO_CHAT,
        until("!!document.getElementById('chat-input')"),
        wait(500),
    )
    r.ev(
        "remembered",
        "[!!document.querySelector('.pop'), document.getElementById('chat-settings').getAttribute('aria-expanded')]",
    )
    r.js("window.__r['/api/job'] = {job: " + json.dumps(job) + "}")
    r.js(
        "[...document.querySelectorAll('.pop .k-btn')].find((b) => b.textContent.trim() === 'Run Chat test').click()"
    )
    r.until("!!document.querySelector('.test-out')", 6000)
    r.ev(
        "out",
        "[document.querySelector('.test-out h3').textContent, document.querySelector('.test-out').textContent]",
    )
    g = r.go(tmp_path, url, limit=150)
    assert g["remembered"] == [True, "true"]
    assert g["out"][0] == "Last action: Chat test finished"
    assert (
        "Score pass: 38 of 40 passed" in g["out"][1]
        and "q1 Which?, no source. Answer: none" in g["out"][1]
        and "·" not in g["out"][1]
    )


@SLOW
@GROUP
def test_a_chat_job_refused_for_disk_space_asks_once_and_continue_anyway_posts_the_same_body_with_override_exactly_once(
    tmp_path, url
):
    """, a chat job (Run Chat test): {disk} opens one confirm with the app's words; Cancel posts nothing more; Continue anyway re-posts
    the same body plus override: true, once."""
    posts = LOGCALLS % "/api/chat/eval"
    dialog = "(() => { const d = [...document.querySelectorAll('.dialog')]; return [d.length, d.length && d[0].querySelector('.dialog-title').textContent, d.length && d[0].querySelector('.dialog-body').textContent]; })()"
    run = "[...document.querySelectorAll('.pop .k-btn')].find((b) => b.textContent.trim() === 'Run Chat test').click()"
    r = Run()
    r.js(
        "window.__r['/api/chat/eval'] = (b) => (b.override ? {ok: true} : {disk: 'Only 1.1 GB is free on C:. This needs about 4 GB.'})"
    )
    r.do(click("#chat-settings"), until("!!document.querySelector('.pop')"))
    r.js(run)
    r.until(DIALOG_OPEN)
    r.ev("dialog", dialog)
    r.ev("first", posts)
    r.do(click("#confirm-no"), until("!document.querySelector('.dialog')"), wait(300))
    r.ev("cancelled", posts)
    r.js(run)
    r.until(DIALOG_OPEN)
    r.do(
        click("#confirm-ok"),
        until(f"({posts}).length === 3"),
        until("!document.querySelector('.dialog')"),
        wait(300),
    )
    r.ev("last", posts)
    g = r.go(tmp_path, url, limit=150)
    assert g["dialog"] == [
        1,
        "Not enough free space",
        "Only 1.1 GB is free on C:. This needs about 4 GB.",
    ]
    assert g["first"] == [{}] and g["cancelled"] == [{}]
    assert g["last"] == [{}, {}, {"override": True}]


@SLOW
@GROUP
@pytest.mark.parametrize(("tz", "hour"), TIMEZONES)
def test_the_past_chats_show_the_local_day_far_from_utc_and_yesterday_by_local_time(
    tmp_path, url, tz, hour
):
    """(test_app_js.py::test_an_old_date_is_the_local_day_far_from_utc): under America/Los_Angeles and Pacific/Auckland a chat from 10 UTC days
    ago, whose UTC date is not its local date, shows the local date in words; one from local yesterday says "yesterday"."""
    patch = (
        "window.__r['/api/chat'].chats = window.__r['/api/chat/list'].chats = [{id: 'c1', title: 'Old', updated: window.__days.old, count: 2}, "
        "{id: 'c2', title: 'Yday', updated: window.__days.yday, count: 2}]; 0"
    )
    r = Run()
    r.ev("days", "window.__days")
    r.ev(
        "side",
        "[...document.querySelectorAll('.chat-list .chat-open')].map((b) => [b.querySelector('.t').textContent, b.querySelector('.d').textContent])",
    )
    r.ev("pick", "[...document.querySelectorAll('#chat-pick option')].map((o) => o.textContent)")
    g = r.go(tmp_path, url, timezone=tz, init=[CHAT_STUB, days_init(tz, hour), patch])
    d = g["days"]
    assert (
        d["zone"] == tz and d["localOld"] != d["utcOld"]
    )  # the zone took, and the UTC date is the wrong one
    old = datetime.strptime(
        d["localOld"], "%Y-%m-%d"
    )  # past a week the date reads "11 Dec" (the year only when it is not this one)
    said = f"{old.day} {old:%b}" + ("" if old.year == datetime.now().year else f" {old.year}")
    assert g["side"] == [["Old", said], ["Yday", "yesterday"]]
    assert g["pick"] == ["New chat", f"Old, {said}", "Yday, yesterday"]


# ---- the narrow layout and the shape of the page ----


@SLOW
@GROUP
def test_at_320_the_list_hides_the_select_shows_and_nothing_scrolls_sideways(tmp_path, url):
    wide = "document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth"
    r = Run()
    r.do({"op": "viewport", "w": 320, "h": 700}, wait(400))
    r.ev(
        "n",
        "[getComputedStyle(document.querySelector('.chat-past')).display, getComputedStyle(document.getElementById('chat-pick')).display, "
        + wide
        + ", document.querySelectorAll('.examples')[0].style.gridTemplateColumns, getComputedStyle(document.querySelector('.examples')).gridTemplateColumns.split(' ').length]",
    )
    r.do(click("#chat-settings"), until("!!document.querySelector('.pop')"), wait(300))
    r.ev(
        "pop",
        "["
        + wide
        + ", document.querySelector('.pop').getBoundingClientRect().right <= innerWidth]",
    )
    g = r.go(tmp_path, url)
    assert g["n"][0] == "none" and g["n"][1] == "block" and g["n"][2] is True and g["n"][4] == 1
    assert g["pop"] == [True, True]


@SLOW
@GROUP
def test_the_composer_stays_above_the_job_line_and_the_page_has_one_log_region(tmp_path, url):
    r = Run()
    r.ev(
        "shape",
        "[document.querySelectorAll('[role=log]').length, document.querySelectorAll('main h1').length, getComputedStyle(document.querySelector('.composer')).position, document.getElementById('chat-log').getAttribute('aria-live'), document.getElementById('chat-log').getAttribute('aria-label')]",
    )
    r.do(click(".chat-open"), until("!!document.querySelector('.msg')"))
    r.js(
        "document.getElementById('chat-log').style.minHeight = '2500px'; window.scrollTo(0, 0)"
    )  # a long conversation: the composer stays fixed at the bottom
    r.ev(
        "sticky",
        "(() => { const b = document.querySelector('.composer').getBoundingClientRect(); return b.bottom <= innerHeight && b.bottom > innerHeight - 200; })()",
    )
    g = r.go(tmp_path, url)
    assert g["shape"] == [1, 1, "fixed", "polite", "Conversation"] and g["sticky"] is True


# ---- accessibility: the P2-2 harness on each state, in light, dark, forced colours, 320 px, 200 % ----

READY_A11Y = "!!document.getElementById('chat-input')"


def _a11y(tmp_path, url, setup=None, hash_="#chat"):
    report = check_a11y(url + hash_, tmp_path, ready_js=READY_A11Y, init=[CHAT_STUB], setup=setup)
    assert report["problems"] == [], report["problems"]


@SLOW
@GROUP
def test_a11y_the_empty_chat_and_the_missing_board(tmp_path, url):
    _a11y(
        tmp_path,
        url,
        "window.__r['/api/chat'] = {...window.__r['/api/chat'], missing: ['embed', 'llm'], llm_error: null, chats: []}; location.hash = '#status'; new Promise((r) => setTimeout(() => { location.hash = '#chat'; setTimeout(r, 600); }, 300))",
    )


@SLOW
@GROUP
def test_a11y_a_conversation_with_citations_sources_and_an_open_passage(tmp_path, url):
    _a11y(
        tmp_path,
        url,
        "document.querySelector('.chat-open').click(); window.__sleep(500).then(() => document.querySelector('.cite').click()).then(() => window.__sleep(500))",
    )


@SLOW
@GROUP
def test_a11y_thinking_streaming_stopped_and_failed(tmp_path, url):
    _a11y(
        tmp_path,
        url,
        "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300).then(() => { window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Part of an answer'}); return window.__sleep(300); })",
    )
    _a11y(
        tmp_path,
        url,
        "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300)",
    )
    _a11y(
        tmp_path,
        url,
        "window.__fail = {status: 500, json: {error: 'The model fell over.'}}; window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(500)",
    )
    _a11y(
        tmp_path,
        url,
        "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300).then(() => { window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Part'}); return window.__sleep(200); }).then(() => { window.__type('x'); document.getElementById('chat-send').click(); return window.__sleep(100); }).then(() => window.__sleep(500)).then(() => document.getElementById('chat-send').click()).then(() => window.__sleep(400))",
    )


@SLOW
@GROUP
def test_a11y_the_composer_with_chips_the_picker_and_the_drop_edge(tmp_path, url):
    _a11y(
        tmp_path,
        url,
        "window.__r['/api/chat/pages'] = "
        + json.dumps(PICK_PAGES)
        + "; window.__pickFile('notes.pdf', 100); window.__sleep(900).then(() => { window.__type('see #He'); return window.__sleep(500); })",
    )
    _a11y(
        tmp_path,
        url,
        "document.querySelector('.chat-sheet').dispatchEvent(new DragEvent('dragenter', {dataTransfer: window.__file('n.pdf', 5), bubbles: true, cancelable: true})); window.__sleep(300)",
    )


@SLOW
@GROUP
def test_a11y_the_settings_popover_and_a_select_open(tmp_path, url):
    _a11y(tmp_path, url, "document.getElementById('chat-settings').click(); window.__sleep(500)")
    _a11y(
        tmp_path,
        url,
        "document.getElementById('chat-settings').click(); window.__sleep(400).then(() => document.getElementById('chat-length').click()).then(() => window.__sleep(400))",
    )


@SLOW
@GROUP
def test_a11y_the_vault_less_chat(tmp_path, url):
    report = check_a11y(
        url + "#chat",
        tmp_path,
        ready_js="!!document.querySelector('.chat-missing strong')",
        init=[CHAT_STUB.replace("{vault: true, missing", "{vault: false, missing")],
    )
    assert report["problems"] == [], report["problems"]


# ---- screenshots: light and dark at 1440 and 320, per state (KEEPFOLD_SHOTS=<folder>) ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    states = {
        "empty": "0",
        "missing": "window.__r['/api/chat'] = {...window.__r['/api/chat'], missing: ['embed', 'llm']}; location.hash = '#status'; new Promise((r) => setTimeout(() => { location.hash = '#chat'; setTimeout(r, 600); }, 300))",
        "conversation": "document.querySelector('.chat-open').click(); window.__sleep(500).then(() => document.querySelector('.cite').click()).then(() => window.__sleep(500))",
        "thinking": "window.__type('why is the sky blue?'); document.getElementById('chat-send').click(); window.__sleep(1500)",
        "streaming": "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300).then(() => { window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Because the air scatters blue light **more** than red'}); return window.__sleep(300); })",
        "failed": "window.__fail = {status: 500, json: {error: 'The model fell over.'}}; window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(500)",
        "stopped": "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300).then(() => { window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Half an answer'}); return window.__sleep(200); }).then(() => window.__sleep(500)).then(() => document.getElementById('chat-send').click()).then(() => window.__sleep(400))",
        "settings": "document.getElementById('chat-settings').click(); window.__sleep(500)",
        "picker": "window.__r['/api/chat/pages'] = "
        + json.dumps(PICK_PAGES)
        + "; window.__type('see #He'); window.__sleep(500)",
        "files": "window.__pickFile('notes.pdf', 100); window.__sleep(900)",
        "drop": "document.querySelector('.chat-sheet').dispatchEvent(new DragEvent('dragenter', {dataTransfer: window.__file('n.pdf', 5), bubbles: true, cancelable: true})); window.__sleep(300)",
        "novault": "window.__r['/api/chat'] = {vault: false}; location.hash = '#status'; new Promise((r) => setTimeout(() => { location.hash = '#chat'; setTimeout(r, 600); }, 300))",
    }
    only = os.environ.get("KEEPFOLD_STATES")
    for state, setup in states.items():
        if only and state not in only.split(","):
            continue
        for scheme in ("light", "dark"):
            for w, h in ((1440, 900), (320, 700)):
                steps = [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": scheme}],
                    },
                    {"op": "viewport", "w": w, "h": h},
                    wait(400),
                    {"op": "eval", "js": setup, "skip": True},
                    wait(400),
                    {"op": "shot", "path": str(d / f"{state}-{scheme}-{w}.png")},
                ]
                got = Run()
                got.steps = steps
                got.go(tmp_path, url, scheme=scheme)
