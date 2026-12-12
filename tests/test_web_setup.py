# ruff: noqa: E501, F811
"""W3c-setup: R5 Setup and R15 the welcome guide in the React build, in a real headless Chrome or Edge under the app's CSP.
Ports INVENTORY R5 and R15's old tests (test_app_js.py :495 boot and upload progress, :669 installs, :814 numbered steps,
:902 the search model card, :1523 browser unticks, :488 the watch form, :2427 texts, :1826 the sweep, :1375 stepped job,
:1106 and :1327 the welcome guide; test_dashboard_js.py :1212 is the Help link, unchanged). Same driver and helpers as
test_web_shell.py; the answers of /api/setup are the server's own, changed per test."""

import copy
import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    url,
    wait,
)
from test_web_status import REC, fnstub, stub

from keepfold import localllm, semantic
from keepfold.app import server, status, wizard

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3cset-shots"))


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (out["errors"], out["csp"])


STATUS = {"rows": [], "first_run": False, "vault": "D:\\Notes", "update": None, "whats_new": {"show": [], "current": None}, "chat_import": True, "land": "setup"}
WELCOME_DONE = {"welcome_done": True, "vault": True}


@pytest.fixture
def base(live, monkeypatch):
    """The server's own /api/setup answer (no runner, no process, no network), to change per test."""
    monkeypatch.setattr(status, "ollama_models", lambda: ["qwen3.5:4b"])
    monkeypatch.setattr(status, "lms_models", lambda: [{"key": "qwen/qwen3.5-2b", "name": "Qwen 3.5 2B", "size": 2 * 10**9, "params": "2B"}])
    monkeypatch.setattr(wizard, "hardware", lambda: {"kind": "gpu", "gb": 8.0, "label": "8 GB of graphics memory (NVIDIA)"})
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
    init = [STUB, stub("/api/status", STATUS), stub("/api/job", {"job": None}), stub("/api/setup", p), stub("/api/app/welcome", welcome),
            stub("/api/egress", {"rows": [], "apps": 0})]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(tmp_path, url, init, steps, hash_="#setup", ready="!!document.querySelector('#step-vault')", **cfg) -> dict:
    out = run_page(tmp_path, url + hash_, [READY, until(ready, 8000), *steps], init=init, limit=int(os.environ.get("KEEPFOLD_LIMIT", 150)), **cfg)
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_EVAL"), reason="debug only")
def test_debug_eval(tmp_path, url, base):
    steps = [ev(j) for j in os.environ["KEEPFOLD_EVAL"].split(";;")]
    if os.environ.get("KEEPFOLD_SHOT"):
        steps += [{"op": "viewport", "w": int(os.environ.get("KEEPFOLD_W", 1440)), "h": int(os.environ.get("KEEPFOLD_H", 900))}, wait(500), {"op": "shot", "path": os.environ["KEEPFOLD_SHOT"]}]
    p = variant(base, vault=1)
    out = page(tmp_path, url, setup_init(p, welcome=json.loads(os.environ.get("KEEPFOLD_WELCOME", json.dumps(WELCOME_DONE)))), steps, hash_=os.environ.get("KEEPFOLD_HASH", "#setup"))
    print("RESULT", json.dumps(out["v"], indent=1), out["errors"], out["csp"])
