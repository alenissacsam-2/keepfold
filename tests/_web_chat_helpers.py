# ruff: noqa: E501, F811
"""What the test_web_chat_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json
import os
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    ev,
    run_page,
    until,
    url,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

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
    '/api/chat/private': {ask: false},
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


CHAT_READY = until("!!document.getElementById('chat-input')", 8000)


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


# ---- the "#" picker (ported, both themes) ----

PICK_PAGES = {
    "pages": [
        {"id": "heap-sort", "title": "Heap <b>sort</b>", "kind": "concept"},
        {"id": "min-heap", "title": "Min heap", "kind": "note"},
        {"id": "heap-paper", "title": "Heaps, a paper", "kind": "resource"},
        {"id": "heap-four", "title": "Heap four", "kind": "note"},
    ]
}
