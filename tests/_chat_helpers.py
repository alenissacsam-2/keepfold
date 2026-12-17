"""Shared fakes for the test_chat_* parts: the loopback streaming runner, the vault fixture, the
chat-turn driver and the date and switch constants."""

import json
import threading
import time
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import FakeEmbed, note

from keepfold import chat, localllm, semantic
from keepfold.events import EventLog
from keepfold.vault import Vault

TODAY = date(2026, 11, 18)


class Stream:
    """A loopback runner that streams `pieces` (and `think` reasoning chunks first) in its
    own format, `delay` seconds apart, and records each request body."""

    def __init__(self, kind="ollama", pieces=("Hello",), think=0, delay=0.0, models=()):
        self.kind, self.pieces, self.think, self.delay = kind, list(pieces), think, delay
        self.bodies, self.sent = [], 0
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                data = json.dumps(
                    {"models": [{"name": m} for m in models]}
                    if kind == "ollama"
                    else {"data": [{"id": m} for m in models]}
                ).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                fake.bodies.append(json.loads(self.rfile.read(n)))
                self.send_response(200)
                self.end_headers()
                for line in fake.lines():
                    try:
                        self.wfile.write(line)
                        self.wfile.flush()
                    except OSError:
                        return
                    fake.sent += 1
                    time.sleep(fake.delay)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=lambda: self.srv.serve_forever(0.05), daemon=True).start()

    def lines(self):
        if self.kind == "ollama":
            for p in self.pieces:
                yield (
                    json.dumps(
                        {"message": {"role": "assistant", "content": p}, "done": False}
                    ).encode()
                    + b"\n"
                )
            yield b'{"message":{"content":""},"done":true}\n'
            return
        for _ in range(self.think):
            yield b'data: {"choices":[{"delta":{"reasoning_content":"hmm"}}]}\n\n'
        for p in self.pieces:
            yield (
                b"data: " + json.dumps({"choices": [{"delta": {"content": p}}]}).encode() + b"\n\n"
            )
        yield b"data: [DONE]\n\n"

    def runner(self, model="gemma3:2b"):
        return localllm.Runner(self.kind, self.base, model)

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def stream():
    made = []

    def make(*a, **k):
        made.append(Stream(*a, **k))
        return made[-1]

    yield make
    for s in made:
        s.close()


MSGS = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]


# ---- retrieval with a date range --------------------------------------------------------------


@pytest.fixture
def vault(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    day = "kind: browse\nprivate: true\ndate: {}\n"
    note(
        root,
        "browse/private/browse-private-2026-11-15.md",
        day.format("2026-11-15"),
        "# Browsing 2026-11-15 (private)\n\n## Topics\n- Car motor repair forum (cars.example)\n",
    )
    note(
        root,
        "browse/private/browse-private-2026-11-14.md",
        day.format("2026-11-14"),
        "# Browsing 2026-11-14 (private)\n\n## Topics\n- Pasta recipe blog (food.example)\n",
    )
    note(
        root,
        "browse/private/browse-private-2026-11-10.md",
        day.format("2026-11-10"),
        "# Browsing 2026-11-10 (private)\n\n## Topics\n- Car motor auction\n",
    )
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor basics.")
    note(
        root,
        "notes/kitchen-day.md",
        "title: Kitchen day\ndate: 2026-11-16\n",
        "# Kitchen day\n\nCooking pasta at home.",
    )
    return Vault(root)


def _paths(found):
    return [p["path"] for p in found]


SECRET = "notes/secret-garage.md"  # a private note: Chat's local model only, never Claude


def _secret(vault):
    note(
        vault.root,
        SECRET,
        "title: Secret garage\nprivate: true\n",
        "# Secret garage\n\nCar motor zanzibarquux stash.",
    )
    return vault


# ---- a turn ------------------------------------------------------------------------------------


def _turn(vault, cid, text, runner, settings=None, cancel=None, on=None):
    events = []

    def emit(ev):
        events.append(ev)
        if on:
            on(ev)

    cid = chat.reply(
        vault,
        cid,
        text,
        runner,
        emit,
        cancel or threading.Event(),
        settings or chat.get_settings(),
        today=TODAY,
    )
    return cid, events


# ---- the "About the user" block (G1) ---------------------------------------------------------

CORE = "# Core\n\n## Core\n- Call me Sam; my project is a graph planner. ^c-abcde\n"


def _me(vault, page, front, body):
    note(vault.root, f"me/{page}.md", front, body)


class Silent(Stream):
    """Streams `first` to the first request and `then` to every later one."""

    def __init__(self, first, then):
        super().__init__("openai", first)
        self.then = then

    def lines(self):
        if len(self.bodies) > 1:
            self.pieces = self.then
        yield from super().lines()


def _site_days(vault, days, llm=None):

    from keepfold.browse import legacy, sites

    for rel, data in ((sites.DAYS, days), (sites.CACHE, {"llm": llm or {}, "hashes": {}})):
        p = vault.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
    legacy.migrate(vault)  # the counts into the browsing store, where they are read


ALL_ON = {"notes": True, "chats": True, "browsing": True, "private": True}


def _study_events(vault):
    log = EventLog(vault)

    def at(day):
        return datetime(2026, 11, day, 12).astimezone()  # local noon: that local day anywhere

    log.append(
        session="cli",
        kind="grade",
        source="tutor",
        now=at(15),
        fields={
            "object": "concept:two-pointers",
            "verdict": "wrong",
            "confidence": 4,
            "mistakes": ["dsa.off-by-one"],
        },
    )
    log.append(
        session="cli",
        kind="taught",
        source="tutor",
        now=at(17),
        fields={"object": "concept:arrays-basics"},
    )
    log.append(
        session="cli",
        kind="grade",
        source="tutor",
        now=at(17),
        fields={"object": "concept:arrays-basics", "verdict": "correct"},
    )
    log.append(
        session="cli",
        kind="ask",
        source="tutor",
        now=at(17),
        fields={"object": "concept:two-pointers", "question": "Why sort first?"},
    )
    log.append(
        session="cli",
        kind="grade",
        source="tutor",
        now=at(17),  # a private concept
        fields={"object": "concept:secret-diary", "verdict": "wrong", "confidence": 4},
    )
