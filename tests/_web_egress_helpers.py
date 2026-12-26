# ruff: noqa: E501, F811
"""What the test_web_egress_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from _web_shell_helpers import (  # noqa: F401  (a fixture)
    ANIMS_DONE,
    READY,
    STUB,
    click,
    ev,
    key,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from _web_status_helpers import REC, stub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

from keepfold import egress as egress_mod
from keepfold.app import wizard

ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src"


SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3cdlg-shots"))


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
    "land": "status",
}


RECENT = (datetime.now(UTC) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")


def egress_rows(**kw) -> list[dict]:
    return [
        {
            "module": "update.py",
            "dest": "github.com",
            "what": "asks for the newest version number",
            "when": "a minute after the app starts and every 6 hours",
            "loopback": False,
            "switch": "app.update_check",
            "on": True,
            "last_run": RECENT,
        },
        {
            "module": "cloudllm.py",
            "dest": "your cloud model's address",
            "what": "sends the text you ask it about",
            "when": "only if you set a cloud model",
            "loopback": False,
            "switch": "cloudllm",
            "on": False,
            "last_run": None,
        },
        {
            "module": "semantic/model_load.py",
            "dest": "huggingface.co",
            "what": "downloads the search model once",
            "when": "when you click Download",
            "loopback": False,
            "switch": "click",
            "on": False,
            "last_run": None,
        },
        {
            "module": "localllm.py",
            "dest": "localhost (Ollama or LM Studio)",
            "what": "talks to the model on this computer",
            "when": "when a model answers",
            "loopback": True,
            "switch": "click",
            "on": None,
            "last_run": None,
        },
    ]


def eg_payload(rows=None, apps=2) -> dict:
    return {"rows": egress_rows() if rows is None else rows, "apps": apps}


def setup(egress=None, *more, **routes) -> list[str]:
    """Init scripts for a page of the new app: the stubbed answers, then the recorder."""
    init = [
        STUB,
        stub("/api/status", STATUS),
        stub("/api/job", {"job": None}),
        stub("/api/egress", egress if egress is not None else eg_payload()),
    ]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(
    tmp_path,
    url,
    init,
    steps,
    hash_="#status",
    ready="!!document.querySelector('#local-badge')",
    **cfg,
) -> dict:
    out = run_page(
        tmp_path, url + hash_, [READY, until(ready, 8000), *steps], init=init, limit=150, **cfg
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


LAB = "#shell-story"


OPEN = [click("#local-badge"), until("!!document.querySelector('#egress')"), wait(400)]


ESC = [key("Escape", "Escape", 27), wait(500)]


def registry(on_update=True, on_cloud=False) -> list[dict]:
    """The real REGISTRY's rows (what /api/egress sends), with the automatic ones set on or off."""
    rows = egress_mod.rows()
    for r in rows:
        if r["loopback"]:
            r["on"] = None
        elif r["switch"] != "click":
            r["on"] = (
                on_update
                if r["module"] == "update.py"
                else on_cloud
                if r["module"] == "cloudllm.py"
                else False
            )
        r["last_run"] = RECENT if r["module"] == "update.py" and on_update else None
    return rows


AXE_RUN = "axe.run(document, {resultTypes: ['violations']}).then((x) => x.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' ' + v.nodes.map((n) => n.target.join(' ')).join(';')))"


DARK = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "dark"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


LIGHT = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "light"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


def axe_both(open_steps, close_steps=()):
    steps = list(open_steps)
    for mode in (LIGHT, DARK):
        steps += [mode, wait(200), until_skip(ANIMS_DONE), ev(AXE_RUN)]
    return steps + [LIGHT, *close_steps]


# ---- Local model ----

SIZES = json.loads(json.dumps(wizard.MODELS))


HW = {"kind": "gpu", "gb": 8.0, "label": "8 GB of graphics memory (NVIDIA)"}


def llm_payload(**kw) -> dict:
    p = {
        "available": True,
        "enabled": False,
        "runner": "ollama",
        "model": "qwen3.5:4b",
        "background_model": None,
        "lms": None,
        "ollama": ["qwen3.5:4b", "qwen3.5:2b"],
        "ollama_state": "running",
        "server_port": None,
        "loaded": [],
        "error": None,
        "models": [
            {"key": "qwen/qwen3.5-2b", "name": "Qwen 3.5 2B", "size": 2 * 10**9, "params": "2B"}
        ],
        "hardware": HW,
        "recommend": SIZES[0],
        "sizes": SIZES,
    }
    p.update(kw)
    return p


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3cdlg-shots), light and dark at 1440 and 320 px ----


def shots(name: str, prefix_steps=()):
    steps = []
    for scheme in ("light", "dark"):
        for w, h in ((1440, 1000), (320, 800)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"{name}-{scheme}-{w}.png")},
            ]
    return list(prefix_steps) + steps
