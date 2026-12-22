# ruff: noqa: E501
"""What the test_web_dash_library_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json
from pathlib import Path

from _web_dash_helpers import STUB, _snap, serve
from _web_shell_helpers import click, key, until
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_brain import APP as BRAIN_APP
from test_web_dash_home import APP as HOME_APP

ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src" / "dash"


READY = until("!!document.querySelector('#view-home h1')")


# ---- the data: a small vault with every kind, a concept with every field, a chat, and hostile text ----

HOSTILE = "<img src=x onerror=window.__pwn=1>"


def page(id, title, kind="note", cluster="c1", **kw) -> dict:
    return {
        "id": id,
        "title": title,
        "kind": kind,
        "cluster": cluster,
        "summary": None,
        "body": "",
        "tags": [],
        "props": {},
        "links": [],
        "date": "2026-11-01",
        "updated": "2026-11-02",
        "source": "",
        "path": f"{id}.md",
        **kw,
    }


P = [
    page(
        "notes/limits",
        "Limits and continuity",
        "concept",
        date="2026-12-01",
        updated="2026-12-10",
        source="Obsidian",
        tags=["calculus"],
        summary="How a function behaves near a point.",
        links=["notes/series", "ghost"],
        props={"aliases": ["epsilon limit"], "author": ["Ada", "Bo"], "see": "[[notes/series]]"},
        body="A limit says where f(x) heads. See [[notes/series]], [[ghost]] and [[notes/limits]] itself, and **epsilon**.\n\nMore text.\n"
        + "\nA long line of the body.\n" * 60,
    ),
    page(
        "notes/series",
        "Series",
        date="2026-12-05",
        updated="2026-12-06",
        body="# Series\n\nA series is a sum. [[notes/limits|Limits]] decide if it converges.\n- item",
        links=["notes/limits"],
    ),
    page(
        "notes/rust",
        "Rust ownership",
        cluster="c2",
        date="2026-10-10",
        updated="2026-12-11",
        source="Obsidian",
        summary="Who frees what.",
        body="Each value has one owner.",
    ),
    page(
        "projects/parser",
        "Parser project",
        "project",
        cluster="c2",
        date="2026-09-01",
        updated="2026-09-02",
    ),
    page("decisions/db", "Pick a database", "decision", date="2026-08-01", updated="2026-08-02"),
    page(
        "chat-cache",
        "Cache design chat",
        "resource",
        cluster=None,
        date="2026-12-03",
        updated="2026-12-03",
        source="Claude",
        body="We talked about caches.",
    ),
    page(
        "media/rust-talk",
        "A Rust talk",
        "resource",
        cluster="c2",
        date="2026-07-07",
        updated="2026-07-08",
        source="YouTube",
    ),
    page(
        "reading/book",
        "A book on types",
        "resource",
        date="2026-06-01",
        updated="2026-06-02",
        source="Pocket",
    ),
    page("people/ada", "Ada", "person", cluster=None, date="2026-05-01", updated="2026-05-02"),
    page(
        "topics/maths", "Maths hub", "note", date="2026-04-01", updated="2026-04-02", tags=["topic"]
    ),
]


CLUSTERS = [
    {"id": "c1", "title": "Maths", "kind": "topic", "count": 7},
    {"id": "c2", "title": "Rust", "kind": "topic", "count": 3},
]


GRAPH = {
    "nodes": [
        {
            "id": "notes/limits",
            "title": "Limits and continuity",
            "kind": "concept",
            "state": "learning",
            "domain": "dom1",
            "area": "area1",
            "next_due": "2026-12-15",
        },
        {"id": "dom1", "title": "Calculus", "kind": "domain"},
        {"id": "area1", "title": "Limits area", "kind": "area", "domain": "dom1"},
    ],
    "links": [],
}


DETAILS = {
    "notes/limits": {
        "leech": "A topic you keep forgetting: forgotten 5 times",
        "answer_secs": 42,
        "mistakes": ["m1"],
        "evidence": [
            {"day": "2026-12-01", "verdict": "correct", "item_type": "quiz", "source": "Claude"},
            {"day": "2026-12-02", "verdict": "wrong", "item_type": "problem", "source": "Codex"},
        ],
        "requires": ["notes/series"],
        "required_by": ["notes/rust"],
        "problems": [{"title": "Epsilon proofs", "status": "open"}],
    }
}


def lib_home(pages=None, **over) -> dict:
    d = {
        "v": "v1",
        "as_of": "2026-12-12T14:05:00+05:30",
        "day": "2026-12-12",
        "owner": {"name": "Asha"},
        "edition": "student",
        "studies": True,
        "pages": P if pages is None else pages,
        "clusters": CLUSTERS,
        "graph": GRAPH,
        "details": DETAILS,
        "mistakes": [{"id": "m1", "title": "Sign slip", "count": 3}],
        "vault_name": "My Vault",
        "help": {"commands_md": "", "glossary_md": ""},
    }
    return {**d, **over}


def app(home=None, extra: str = "") -> list:
    return [STUB, serve(home if home is not None else lib_home()) + HOME_APP + BRAIN_APP + extra]


def snap(tmp_path, home, name="lib.html") -> str:
    from datetime import datetime

    return _snap(
        tmp_path,
        {
            **home,
            "as_of": datetime.now().astimezone().isoformat(timespec="seconds"),
            "day": datetime.now().strftime("%Y-%m-%d"),
        },
        name,
    )


SETV = "const setv = (sel, v, evt = 'input') => { const e = document.querySelector(sel); Object.getOwnPropertyDescriptor(e.constructor.prototype, 'value').set.call(e, v); e.dispatchEvent(new Event(evt, { bubbles: true })); };"


SLEEP = "const sleep = (ms) => new Promise((r) => setTimeout(r, ms));"


def A(js: str) -> str:
    return "(async () => {" + SETV + SLEEP + js + "})()"


def tab(name: str) -> dict:
    return click(f"#tab-{name}")


LIBTAB = [READY, tab("library"), until("!!document.querySelector('#ltable, .lib-empty')")]


TITLES = "[...document.querySelectorAll('#ltable tbody tr')].map((r) => r.querySelector('.lib-ttl .linkbtn').textContent)"


COUNT = "document.querySelector('#lcount').textContent"


ACT = "(() => { const a = document.activeElement; return a ? [a.tagName, a.id, a.textContent.trim().slice(0, 40), a.getAttribute('aria-label')] : null; })()"


RDR = "!!document.querySelector('#reader')"


RH2 = "document.querySelector('#reader h2')"


READER = "document.body.dataset.reader || null"


ESC = key("Escape", "Escape", 27)


def focus_is(sel: str) -> str:
    return f"(() => {{ const a = document.activeElement, e = document.querySelector({json.dumps(sel)}); return !!a && a === e; }})()"


# ---- 9. From this chat ----

FROM = r"""
window.__undo = []; window.__undone = false;
window.__stub['/api/page/from'] = (url) => ({ rows: url.searchParams.get('id') === 'chat-cache' ? [
  { event: 'e1', day: '2026-12-05', kind: 'filed', in_effect: !window.__undone, hubs: ['topics/hostile'] },
  { event: 'e2', day: '2026-12-05', kind: 'linked', in_effect: true, add: ['no-such-page'] },
  { event: 'e0', day: '2026-12-04', kind: 'filed', in_effect: false, hubs: ['topics/maths'] }] : [] });
window.__stub['/api/night/undo'] = (url, o) => { window.__undo.push(JSON.parse(o.body)); window.__undone = true; return { undone: 1 }; };
"""


CHATS = [
    *P,
    page("topics/hostile", HOSTILE),
    page("chat-empty", "An empty chat", "resource", cluster=None, source="Claude"),
]


# ---- 10. a relock or a removal closes an open page at once ----

SECRET = "secret diary text"


PRIV = page(
    "private/diary",
    "Private diary",
    date="2026-12-12",
    updated="2026-12-12",
    body=SECRET,
    private=True,
)


RELOCK = f"""
window.__priv = {json.dumps(lib_home([PRIV, *P]))}; window.__pub = {json.dumps(lib_home())};
window.__stub['/api/home'] = (url) => (url.search.includes('private=1') ? window.__priv : window.__pub);
window.__stub['/api/home/unlock'] = {{ unlocked: true }};
"""


SAID = "document.querySelector('#announce').textContent"


# ---- 12. untrusted text: nothing a note says becomes an element or a link ----

EVIL = page(
    "evil/note",
    HOSTILE,
    summary=HOSTILE,
    props={"note": HOSTILE, "tags": ["a", HOSTILE]},
    tags=[HOSTILE],
    date="2026-12-12",
    updated="2026-12-12",
    body=f"before ![x](y) after [a](javascript:window.__pwn=2) end {HOSTILE} <b>bold</b> <script>window.__pwn=3</script>\n\n[b](https://evil.example/p) and ![](data:image/svg+xml;base64,AAAA) done\n\n> {HOSTILE}\n\n| h |\n|---|\n| {HOSTILE} |\n",
    links=["evil/note"],
)
