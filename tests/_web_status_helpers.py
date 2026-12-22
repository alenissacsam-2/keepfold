# ruff: noqa: E501, F811
"""What the test_web_status_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json

from _web_shell_helpers import (  # noqa: F401  (a fixture)
    READY,
    STUB,
    run_page,
    until,
    url,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

# every POST and every URL asked, with its body; the answer of a job route follows the last POST
REC = r"""
window.__posts = []; window.__urls = []; window.__last = ''; window.__release = [];
const f0 = window.fetch;
window.fetch = (u, o) => {
  const p = new URL(u, location.href);
  window.__urls.push((o && o.method || 'GET') + ' ' + p.pathname + p.search);
  if (o && o.method === 'POST') { window.__posts.push([p.pathname, typeof o.body === 'string' || o.body == null ? JSON.parse(o.body || 'null') : {file: o.body.name, size: o.body.size}]); window.__last = p.pathname; }
  return f0(u, o);
};
window.__copied = []; window.__clip = 'ok';
Object.defineProperty(navigator, 'clipboard', { value: { writeText: (t) => (window.__clip === 'ok' ? (window.__copied.push(t), Promise.resolve()) : Promise.reject(new Error('blocked'))) } });
"""


ROW_VAULT = {
    "id": "vault",
    "label": "Notes folder",
    "state": "ok",
    "value": "D:\\Notes",
    "detail": "Found and readable.",
    "count": 1234,
}


ROW_STALE = {
    "id": "history",
    "label": "Browsing history",
    "state": "warn",
    "value": "last import {ago}",
    "at": "2026-01-01T00:00:00Z",
    "detail": "Last import {ago}: newer visits are not in Keepfold yet.",
    "import": ["chrome/Default"],
    "login_hint": True,
    "action": {"label": "Open", "go": "browse"},
}


ROW_OFF = {
    "id": "llm",
    "label": "Local model",
    "state": "off",
    "value": "not set up",
    "detail": "Chat needs it.",
    "action": {"label": "Open", "go": "llm"},
}


ROW_BAD = {
    "id": "config",
    "label": "Settings file",
    "state": "bad",
    "value": "unreadable",
    "detail": "Keepfold cannot read its settings.",
    "fix": {"post": "/api/config/restore", "label": "Restore the last good copy"},
}


UPDATE = {"current": "0.6.4", "mode": "installer", "ready": None, "auto": True, "previous": None}


NEWS = {"version": "0.6.4", "items": ["Faster <b>lists</b>.", "Dates."], "do": ["Reload it."]}


def payload(**kw) -> dict:
    p = {
        "rows": [ROW_VAULT, ROW_OFF],
        "first_run": False,
        "vault": "D:\\Notes",
        "update": dict(UPDATE),
        "whats_new": {"show": [], "current": None},
        "chat_import": True,
        "issue_url": "https://github.com/example/keepfold/issues/new",
        "connects": ["GitHub: update checks", "ollama.com: the model you pick"],
        "land": "status",
    }
    p.update(kw)
    return p


HOTKEY = {
    "desktop": True,
    "key": "ctrl+alt+space",
    "taken": False,
    "note": None,
    "choices": [
        {"key": "ctrl+alt+space", "label": "Ctrl+Alt+Space"},
        {"key": "win+alt+space", "label": "Win+Alt+Space"},
        {"key": "ctrl+alt+k", "label": "Ctrl+Alt+K"},
        {"key": "off", "label": "Off"},
    ],
}


def stub(path: str, value) -> str:
    return f"window.__stub[{json.dumps(path)}] = {json.dumps(value)}; 0"


def fnstub(path: str, js: str) -> str:
    return f"window.__stub[{json.dumps(path)}] = {js}; 0"


def job_ended(name="Checking for updates", section="update", **kw) -> dict:
    j = {
        "name": name,
        "section": section,
        "running": False,
        "cancellable": False,
        "line": "",
        "seconds": 2,
        "error": None,
        "result": {"ok": True},
        "progress": None,
    }
    return {"job": {**j, **kw}}


def setup(p=None, *more, hotkey=HOTKEY, **routes) -> list[str]:
    """Init scripts for a Status page: the stubbed answers, then the recorder."""
    init = [
        STUB,
        stub("/api/status", p if p is not None else payload()),
        stub("/api/app/hotkey", hotkey),
        stub("/api/status/report", {"text": "keepfold report: all fine"}),
        stub("/api/job", {"job": None}),
    ]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(tmp_path, url, init, steps, **cfg) -> dict:
    out = run_page(
        tmp_path,
        url + "#status",
        [READY, until("!!document.querySelector('#computer')", 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


def apage(tmp_path, url, init, steps, **cfg) -> dict:
    """The Appearance and sound page (where Quick capture's key lives now), with the same stubs as Status."""
    out = run_page(
        tmp_path,
        url + "#settings/appearance",
        [READY, until("!!document.querySelector('#hotkey-field')", 8000), *steps],
        init=init,
        limit=150,
        **cfg,
    )
    out["v"] = out["vals"][2:]
    return out


POSTS = "window.__posts"


NOERR = "assert out['errors'] == [] and out['csp'] == [] and out['styles'] == 0, (out['errors'], out['csp'])"


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


ROW_RESUME = {
    "id": "resume",
    "label": "Review",
    "state": "warn",
    "value": "Night facts paused",
    "detail": "You undid some.",
    "resume": "night_facts",
}


REPORT = "[...document.querySelectorAll('#report button')].map((b) => b.textContent)"


GO_BACK = "#go-back .kr-acts button"


# ---- accessibility: the P2-2 harness on every state (light, forced colours, contrast, dark, 320 px, 200 % zoom, text spacing) ----

FULL = payload(
    rows=[ROW_VAULT, ROW_STALE, ROW_RESUME, ROW_BAD, ROW_OFF],
    whats_new={
        "show": [NEWS, {"version": "0.6.3", "items": ["Chat steps."], "do": []}],
        "current": NEWS,
    },
    update={
        **UPDATE,
        "previous": "0.6.3",
        "ready": {
            "version": "0.7.0",
            "mode": "installer",
            "notes_url": "https://example.com/notes",
        },
    },
)
