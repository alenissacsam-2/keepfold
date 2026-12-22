# ruff: noqa: E501, F811
"""What the test_web_setup_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import copy
import json
import os
from pathlib import Path

import pytest
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    READY,
    STUB,
    live,
    run_page,
    until,
    url,
    wait,
)
from _web_status_helpers import REC, stub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

from keepfold.app import status, wizard

ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src"


SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3cset-shots"))


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


STATUS = {
    "rows": [],
    "first_run": False,
    "vault": "D:\\Notes",
    "update": None,
    "whats_new": {"show": [], "current": None},
    "chat_import": True,
    "land": "setup",
}


WELCOME_DONE = {"welcome_done": True, "vault": True}


@pytest.fixture
def base(live, monkeypatch):
    """The server's own /api/setup answer (no runner, no process, no network), to change per test."""
    monkeypatch.setattr(status, "ollama_models", lambda: ["qwen3.5:4b"])
    monkeypatch.setattr(
        status,
        "lms_models",
        lambda: [
            {"key": "qwen/qwen3.5-2b", "name": "Qwen 3.5 2B", "size": 2 * 10**9, "params": "2B"}
        ],
    )
    monkeypatch.setattr(
        wizard,
        "hardware",
        lambda: {"kind": "gpu", "gb": 8.0, "label": "8 GB of graphics memory (NVIDIA)"},
    )
    monkeypatch.setattr(wizard, "_ram_gb", lambda: 16.0)
    return live.setup()


def variant(base, **done):
    """A copy of the setup answer with the named steps done: vault, embed, history, llm, connect (an app 'x', found)."""
    v = copy.deepcopy(base)
    v["connect"] = [{"id": "x", "label": "X", "detected": True, "connected": "connect" in done}]
    v["imports"] = {}
    v["vault"]["done"] = "vault" in done
    v["embed"]["done"] = "embed" in done
    v["history"]["done"] = "history" in done
    v["test"]["done"] = "llm" in done
    return v


def setup_init(p, *more, welcome=WELCOME_DONE, **routes) -> list[str]:
    """Init scripts for the Setup page: the stubbed answers, then the recorder."""
    init = [
        STUB,
        stub("/api/status", STATUS),
        stub("/api/job", {"job": None}),
        stub("/api/setup", p),
        stub("/api/app/welcome", welcome),
        stub("/api/egress", {"rows": [], "apps": 0}),
    ]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(
    tmp_path,
    url,
    init,
    steps,
    hash_="#setup",
    ready="!!document.querySelector('#step-vault')",
    **cfg,
) -> dict:
    out = run_page(
        tmp_path,
        url + hash_,
        [READY, until(ready, 8000), *steps],
        init=init,
        limit=int(os.environ.get("KEEPFOLD_LIMIT", 150)),
        **cfg,
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


# ---- probes ----
def act(js: str) -> dict:
    """An eval that gives no answer (a click, a typed value)."""
    return {"op": "eval", "js": js, "skip": True}


def uw(js: str, ms: int = 5000) -> dict:
    """An until that gives no answer, so the indices of the answers stay those of the evals."""
    return {"op": "until", "js": js, "ms": ms, "skip": True}


SET = "window.__set = (sel, v) => { const i = document.querySelector(sel); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, v); i.dispatchEvent(new Event('input', {bubbles: true})); return 1; }; 0"


BTN = "window.__btn = (scope, text) => [...document.querySelectorAll(scope + ' button, ' + scope + ' a')].find((b) => b.textContent.trim() === text); 0"


ROWS = """(sel) => [...document.querySelectorAll(sel + ' .kr-row')].map((r) => ({ id: r.id, label: r.querySelector('.kr-label').textContent, value: (r.querySelector('.kr-val') || {}).textContent || null,
  detail: (r.querySelector('.kr-detail') || {}).textContent || null, state: (r.querySelector('.k-state') || {}).textContent || null,
  btns: [...r.querySelectorAll('.kr-acts .k-btn')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.disabled, b.getAttribute('aria-describedby'), b.getAttribute('href')]) }))"""


RO = lambda sel: f"({ROWS})({json.dumps(sel)})"  # noqa: E731


OPEN_ALL = "[...document.querySelectorAll('.st-step-band .k-btn')].filter((b) => /^(Open|Edit):/.test(b.getAttribute('aria-label'))).forEach((b) => b.click()); 0"


ENDED = lambda **kw: job_ended_(**kw)  # noqa: E731


def job_ended_(name="Setting up the vault", section="setup", **kw) -> dict:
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


def sp(base, *more, **routes):
    return setup_init(base, SET, BTN, *more, **routes)


def llm_step(base, **kw):
    v = variant(base, vault=1, connect=1, embed=1, history=1)
    v["runner"] = {
        "done": False,
        "recommend": "ollama",
        "ollama": {"found": False, "serving": False, "state": "not_installed"},
        "lmstudio": {
            "found": False,
            "page": "https://lmstudio.ai/download",
            "state": "not_installed",
        },
        "install": {
            "run": ["winget", "install", "--id", "Ollama.Ollama"],
            "source": "winget package Ollama.Ollama, from ollama.com",
            "size": "about 1 GB",
            "page": "https://ollama.com/download",
            "license": "https://github.com/ollama/ollama/blob/main/LICENSE",
        },
    }
    v["model"]["installed"] = []
    v["test"] = {"done": False, "model": None, "runner": None}
    for k, val in kw.items():
        v[k] = {**v[k], **val} if isinstance(val, dict) and isinstance(v.get(k), dict) else val
    return v


FIRST = {"welcome_done": False, "vault": True}


WGP = "window.__posts.filter((p) => p[0] === %s).map((p) => p[1])"


posted = lambda path: WGP % json.dumps(path)  # noqa: E731


NEXT = act("document.getElementById('wg-next').click(); 0")


BACK = act("document.getElementById('wg-back').click(); 0")


def wg_variant(base, **done):
    v = variant(base, **done)
    v["switches"] = {
        "update_check": True,
        "autostart": {
            "supported": True,
            "enabled": False,
            "label": "Start with Windows",
            "asked": False,
        },
    }
    return v


def wg_init(p, *more, welcome=FIRST, **routes):
    r = {
        "/api/connect/running": {"running": []},
        "/api/import/pickup": {"remind": False, "found": None},
        "/api/xray": {"clients": []},
        "/api/setup/intent": {},
        "/api/open": {},
        "/api/app/autostart": {},
        "/api/app/update-check": {},
    }
    r.update(routes)
    return setup_init(p, SET, BTN, *more, welcome=welcome, **r)


def wg_page(
    tmp_path,
    url,
    p,
    steps,
    *more,
    welcome=FIRST,
    hash_="#setup",
    ready="!!document.querySelector('#wg-next')",
    **routes,
):
    cfg = routes.pop("cfg", {})
    return page(
        tmp_path,
        url,
        wg_init(p, *more, welcome=welcome, **routes),
        [wait(500), *steps],
        hash_=hash_,
        ready=ready,
        **cfg,
    )  # the sheet unfolds and takes focus first
