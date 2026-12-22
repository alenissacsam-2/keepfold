# ruff: noqa: E501, F811
"""What the test_web_browse_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json

from _web_shell_helpers import (  # noqa: F401  (a fixture)
    READY,
    STUB,
    ev,
    run_page,
    until,
    url,
)
from _web_status_helpers import REC, stub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

CATS = ["adult", "health", "money", "betting", "dating", "sexuality", "drugs", "selfharm"]


AUDIENCE = {"adult": "skip", **dict.fromkeys(CATS[1:], "local")}


SETTINGS = {
    "available": True,
    "visible_to_claude": False,
    "private_mcp": False,
    "adult": "skip",
    "sensitive": "private",
    "deny": ["ads.example.net"],
    "allow": [],
    "private": [],
    "categories": CATS,
    "hidden_from_claude": CATS[1:],
    "skip_categories": ["adult"],
    "auto_import_hours": 6,
    "audience": AUDIENCE,
}


CHROME = {"key": "chrome/Default", "browser": "chrome", "profile": "Default", "skip": True}


COMET = {"key": "comet/Default", "browser": "comet", "profile": "Default", "skip": False}


HISTORY = {
    "available": True,
    "imported": "2026-12-10T08:00:00Z",
    "scanned": False,
    "sources": [CHROME, COMET],
}


CLOUD = {
    "cloud_processing": False,
    "provider": None,
    "model": None,
    "base_url": None,
    "api_key_env": None,
    "key_set": False,
    "presets": ["openai", "openrouter", "gemini", "anthropic"],
    "runs": [],
}


RUN = {
    "ts": "2026-12-10T08:00:00Z",
    "provider": "openai",
    "model": "gpt-x",
    "items": 12,
    "chars": 3400,
    "skipped": 1,
}


LOGIN = {"supported": True, "exists": False, "command": "keepfold-receiver --background"}


def view(**kw) -> dict:
    v = {
        "available": True,
        "settings": dict(SETTINGS),
        "last_processed": "2026-12-10T08:00:00Z",
        "login": dict(LOGIN),
        "history": dict(HISTORY),
        "cloud": dict(CLOUD),
    }
    v.update(kw)
    return v


FULL = view(
    cloud={
        **CLOUD,
        "cloud_processing": True,
        "provider": "custom",
        "model": "gpt-x",
        "base_url": "https://example.com/v1",
        "api_key_env": "TEST_KEY",
        "key_set": True,
        "runs": [RUN],
    }
)


NONE_FOUND = view(history={"available": True, "imported": None, "scanned": False, "sources": []})


SCANNED = view(
    history={
        **HISTORY,
        "scanned": True,
        "sources": [
            {
                **CHROME,
                "visits": 1204,
                "first": "2026-09-01",
                "last": "2026-12-09",
                "dropped": 31,
                "private": 12,
            },
            {
                **COMET,
                "visits": 88,
                "first": "2026-11-20",
                "last": "2026-12-09",
                "dropped": 0,
                "private": 0,
            },
            {
                "key": "firefox/x",
                "browser": "firefox",
                "profile": "x",
                "skip": False,
                "error": "locked",
            },
        ],
    }
)


CHAT = {"title": "Heaps and sorting", "app": "Claude", "date": "2026-11-02", "category": "health"}


CHAT2 = {
    "title": "<img src=x onerror=alert(1)> [[secret-page]] ![x](http://e.x/a.png)",
    "app": "ChatGPT",
    "date": "2026-10-20",
    "category": "money",
}


LOCKED = {
    "rows": [],
    "total": 3,
    "offset": 0,
    "locked": True,
    "by_category": {"health": 1, "money": 1, "dating": 1},
}


OPEN1 = {
    "rows": [CHAT, CHAT2],
    "total": 3,
    "offset": 0,
    "locked": False,
    "by_category": {"health": 1, "money": 1, "dating": 1},
}


# GET /api/browse/private-chats?offset=N: a page by its offset (the stub sees no query), from window.__pages
PAGER = r"""
window.__pages = {}; window.__said = [];
const f1 = window.fetch;
window.fetch = (u, o) => {
  const p = new URL(u, location.href);
  if (p.pathname === '/api/browse/private-chats') {
    const v = window.__pages[p.searchParams.get('offset') || '0'];
    if (v === 'fail') return Promise.resolve(new Response(JSON.stringify({error: 'The chat list could not be read.'}), {status: 500}));
    return Promise.resolve(new Response(JSON.stringify(v), {status: 200}));
  }
  return f1(u, o);
};
new MutationObserver(() => { for (const id of ['announce', 'alert']) { const t = (document.getElementById(id) || {}).textContent; if (t) window.__said.push(t); } })
  .observe(document, {subtree: true, childList: true, characterData: true});
window.__console = [];
for (const k of ['log', 'info', 'warn', 'error', 'debug']) { const o = console[k].bind(console); console[k] = (...a) => { window.__console.push(a.map(String).join(' ')); o(...a); }; }
"""


def pages(**by_offset) -> str:
    return (
        "Object.assign(window.__pages, "
        + json.dumps({k.lstrip("o"): v for k, v in by_offset.items()})
        + "); 0"
    )


def setup(v=None, chats=None, *more, **routes) -> list[str]:
    """Init scripts for the Browsing page: the stubbed answers, the chat pager, then the recorder."""
    init = [
        STUB,
        stub("/api/browse", v if v is not None else view()),
        stub("/api/job", {"job": None}),
        PAGER,
        pages(o0=chats if chats is not None else LOCKED),
    ]
    init += [stub(k, r) for k, r in routes.items()]
    return init + list(more) + [REC]


READY_B = "!!document.querySelector('#s-browse [data-state=ready]') && !(document.querySelector('#b-chats') || {textContent: ''}).textContent.includes('Loading')"


def page(tmp_path, url, init, steps, **cfg) -> dict:
    out = run_page(
        tmp_path,
        url + "#browse",
        [READY, until(READY_B, 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


def typ(sel: str, text: str) -> dict:
    """Type into a React field: the native setter, then an input event."""
    return ev(
        f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.focus(); Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e), 'value').set.call(e, {json.dumps(text)}); e.dispatchEvent(new Event('input', {{bubbles: true}})); return true; }})()"
    ) | {"skip": True}


def commit(sel: str, text: str) -> dict:
    """Set an uncontrolled field and fire its native change event (what a blur or Enter does)."""
    return ev(
        f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.value = {json.dumps(text)}; e.dispatchEvent(new Event('change', {{bubbles: true}})); return true; }})()"
    ) | {"skip": True}


def press(scope: str, text: str) -> dict:
    """Click the button with this exact text inside the scope (by its own click, so the busy mark runs)."""
    return ev(
        f"(() => {{ const b = [...document.querySelector({json.dumps(scope)}).querySelectorAll('button')].find((x) => x.textContent === {json.dumps(text)}); b.click(); return !!b; }})()"
    ) | {"skip": True}


def run(js: str) -> dict:
    """Run a script; its answer is not one of the step answers."""
    return ev(js) | {"skip": True}


def wt(js: str, ms: int = 5000) -> dict:
    """Wait until the script is true; its answer is not one of the step answers."""
    return until(js, ms) | {"skip": True}


POSTS = "window.__posts"


URLS = "window.__urls"
