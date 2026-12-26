# ruff: noqa: E501, F811
"""What the test_web_dash_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json

import pytest
from _web_shell_helpers import key, run_page, until, wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

from keepfold import dashboard

URL = "http://127.0.0.1:%d/?t=%s"


READY = until("!!document.querySelector('#view-home h1')")


# ---- a small home, the answers of a fake app, and what the page sees ----

PAGES = [
    {
        "id": "notes/limits",
        "title": "Limits and continuity",
        "kind": "concept",
        "cluster": "c1",
        "summary": "How a function behaves near a point.",
        "body": "A limit says where f(x) heads. See [[notes/series]] and **epsilon**.",
        "tags": ["calculus"],
        "props": {},
        "links": [],
    },
    {
        "id": "notes/series",
        "title": "Series",
        "kind": "note",
        "cluster": "c1",
        "summary": None,
        "body": "# Series\n\nA series is a sum of terms. [[notes/limits|Limits]] decide if it converges.",
        "tags": [],
        "props": {},
        "links": [],
    },
    {
        "id": "notes/rust",
        "title": "Rust ownership",
        "kind": "note",
        "cluster": "c2",
        "summary": "Who frees what.",
        "body": "Each value has one owner.",
        "tags": [],
        "props": {},
        "links": [],
    },
]


COMMANDS = (
    "| Command | What it does |\n|---|---|\n| `/keepfold review` | Review what is due |\n| `/keepfold save` | Save this chat |\n"
    "| `keepfold doctor` | Check the setup |\n| Plain text | Not a command |\n"
)


def home_data(**over) -> dict:
    d = {
        "v": "v1",
        "as_of": "2026-12-12T14:05:00+05:30",
        "day": "2026-12-12",
        "owner": {"name": "Asha"},
        "edition": "student",
        "pages": PAGES,
        "clusters": [{"id": "c1", "title": "Maths"}, {"id": "c2", "title": "Rust"}],
        "help": {"commands_md": COMMANDS, "glossary_md": ""},
    }
    return {**d, **over}


# window.__stub[path] = value, a function (url, options) or 'fail'; window.__calls lists every call
STUB = r"""
window.__stub = {}; window.__calls = []; window.__kfUndoMs = 0; // no hold: an answer is posted at once (the Undo hold has its own tests)
const real = window.fetch.bind(window);
window.fetch = (u, o) => {
  const url = new URL(u, location.href), p = url.pathname;
  window.__calls.push((o && o.method || 'GET') + ' ' + p + url.search);
  const s = window.__stub[p];
  if (s === undefined) return real(u, o);
  const v = typeof s === 'function' ? s(url, o) : s;
  if (v === 'fail') return Promise.reject(new TypeError('Failed to fetch'));
  const pending = v && v.then ? v : Promise.resolve(v);
  return pending.then((v) => v === 'fail' ? Promise.reject(new TypeError('Failed to fetch'))
    : new Response(JSON.stringify(v.json === undefined ? v : v.json), { status: v.status || 200 }));
};
window.__copied = [];
Object.defineProperty(navigator, 'clipboard', { value: { writeText: (t) => { window.__copied.push(t); return Promise.resolve(); } }, configurable: true });
"""


def serve(home=None, version=None, **extra) -> str:
    """JS that makes the stub answer /api/home and /api/home/version like a quiet app."""
    h = json.dumps(home if home is not None else home_data())
    v = json.dumps(
        version if version is not None else {"v": "v1", "private": False, "update": None}
    )
    return f"window.__stub['/api/home'] = {h}; window.__stub['/api/home/version'] = {v};" + "".join(
        extra.values()
    )


def clock_at(hour: int, minute: int = 0) -> str:
    """A script that sets the page's clock to today at hour:minute (local), still ticking, so the greeting can be checked by the hour."""
    return (
        f"(() => {{ const R = Date, off = new R(2026, 11, 21, {hour}, {minute}).getTime() - R.now();"
        " class D extends R { constructor(...a) { a.length ? super(...a) : super(R.now() + off); } static now() { return R.now() + off; } }"
        " window.Date = D; })();"
    )


def page(init: str = "", **kw) -> list:
    return [STUB, serve() + init]


@pytest.fixture
def url(live):
    return URL % (live.port, live.token)


def focus_new(tag: str, **attrs) -> dict:
    """A step that adds an element to <main> and focuses it (an input, a brain host...)."""
    return {
        "op": "eval",
        "js": f"(() => {{ const e = Object.assign(document.createElement({tag!r}), {json.dumps(attrs)}); document.querySelector('main').append(e); e.focus(); return 1; }})()",
    }


def clean(out: dict) -> None:
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
        out["styles"],
    )


# the dashboard group's places among the sidebar rows (every row is a hash link now: one document holds the app's pages too)
PLACES = "[...document.querySelectorAll('.ks-side a.ks-item')].filter((a) => /^#(home|brain|study)$/.test(a.getAttribute('href')))"


TABS = f"{PLACES}.map((a) => a.textContent.trim())"


SEL = "(() => { const a = document.querySelector('.ks-side [aria-current=page]'); return a && a.textContent.trim(); })()"


OPEN = "!!document.querySelector('.palette')"


# ---- named steps: the answer of each is read back by its name, not its place ----


def E(name: str, js: str) -> dict:
    return {"op": "eval", "js": js, "as": name}


def U(name: str, js: str, ms: int = 5000, soft: bool = False) -> dict:
    """A condition wait; one that gives up ends the run, unless `soft` (a later step then reads what is left)."""
    return {"op": "until", "js": js, "ms": ms, "as": name, **({"soft": True} if soft else {})}


def run(tmp_path, url, steps, **cfg) -> dict:
    out = run_page(tmp_path, url, steps, **cfg)
    out["by"] = {s["as"]: r for s, r in zip(steps, out["results"], strict=True) if "as" in s}
    return out


def type_text(text: str, settle: bool = True) -> list:
    """Keys for `text` (the palette's own text is selected on open, so it replaces the last query), then a
    wait that outlasts the 120 ms debounce."""
    keys = [key(c, "Key" + c.upper() if c.isalpha() else "Space", ord(c.upper())) for c in text]
    return keys + [wait(300)] if settle else keys


EYES = "document.querySelector('.ks-mascot .mascot').dataset.state"


OPEN_PAL = [
    {
        "op": "eval",
        "js": "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })); 1",
    },
    U("open", OPEN),
]


# ---- 4. the data store ----


def _fresh(**over) -> str:
    return "window.__n = 0; window.__stub['/api/home'] = " + over.pop("home", "() => ({})") + ";"


CHIP = "(document.querySelector('.ks-state') || {}).textContent || null"


def _lock_stubs(unlock: str = "{ unlocked: true, message: '' }") -> str:
    pub, priv = (
        json.dumps(home_data()),
        json.dumps(
            home_data(
                v="v3",
                pages=[
                    *PAGES,
                    {**PAGES[0], "id": "p/secret", "title": "Private thing", "private": True},
                ],
            )
        ),
    )
    return (
        f"window.__stub['/api/home'] = (u) => u.searchParams.get('private') ? {priv} : {pub};"
        f"window.__stub['/api/home/unlock'] = () => ({unlock}); window.__stub['/api/home/lock'] = () => ({{ unlocked: false, message: '' }});"
    )


LOCK = "button[aria-label$='private items']"


# ---- the header (X4): greeting, clock, wordmark, eyes, chips, buttons ----


def at_hour(h: int) -> str:
    """A page init that makes `new Date()` (no arguments) the given hour of 12 Dec 2026."""
    return f"{{ const R = Date; window.Date = class extends R {{ constructor(...a) {{ if (a.length) super(...a); else super(2026, 11, 12, {h}, 0, 0); }} }}; }}"


# ---- 5. the snapshot ----


def _snap(tmp_path, data: dict, name: str = "snap.html") -> str:
    f = tmp_path / name
    f.write_text(dashboard.render_dash_snapshot(data), encoding="utf-8")
    return f.as_uri()


def _now_iso(hours_ago: float = 0.0) -> str:
    from datetime import datetime, timedelta

    return (datetime.now().astimezone() - timedelta(hours=hours_ago)).isoformat(timespec="seconds")
