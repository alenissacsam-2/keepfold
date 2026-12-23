# ruff: noqa: E501, F811
"""What the test_web_told_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json
from datetime import UTC, datetime, timedelta

import pytest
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

TS = "%Y-%m-%dT%H:%M:%SZ"


NOW = datetime.now(UTC)


HOURS3 = (NOW - timedelta(hours=3)).strftime(TS)


DAYS2 = (NOW - timedelta(days=2)).strftime(TS)


ENGINES = {
    "id": "engines",
    "kind": "page",
    "title": "<b>Engines</b>",
    "pinned": False,
    "muted": False,
}


PRIVATE = {"kind": "page", "title": "a private page", "token": "t1", "pinned": False, "muted": True}


PROFILE = {"id": "me/profile", "kind": "me", "title": "Profile"}


LINE = {
    "id": "^c-abcde",
    "kind": "claim",
    "title": "Uses Pipenv for every project.",
    "where": "preferences · Coding",
    "pinned": False,
    "muted": False,
}


RACING = {**LINE, "id": "^c-fghij", "title": "Weekend motor racing fan."}


CALL = {
    "ts": HOURS3,
    "tool": "keepfold_prime",
    "chars": 900,
    "served": [{"block": "related", "items": [ENGINES]}],
    "trimmed": [{"block": "profile", "items": [PROFILE]}],
}


EMPTY_CALL = {"ts": HOURS3, "tool": "keepfold_context", "chars": 0, "served": [], "trimmed": []}


PROFILES = {"profiles": [{"match": "claude", "scopes": ["all"]}], "unknown": ["core"]}


WIDE = {"n": 64, "day": DAYS2[:10], "end": DAYS2}


CLAUDE = {
    "client": "Claude Code",
    "name": "claude-code",
    "total": 4,
    "scopes": ["all"],
    "rule": "claude",
    "shared": ["Claude Desktop"],
    "often": [{**ENGINES, "count": 3}],
    "wide": WIDE,
    "calls": [CALL, EMPTY_CALL],
}


MYSTERY = {
    "client": "mystery-app",
    "name": "mystery-app",
    "total": 1,
    "scopes": ["core"],
    "rule": None,
    "shared": [],
    "often": [],
    "wide": None,
    "calls": [],
}


UNNAMED = {
    "client": "unknown",
    "name": "",
    "total": 2,
    "scopes": ["core"],
    "rule": None,
    "shared": [],
    "often": [],
    "wide": None,
    "calls": [],
}


VIEW = {
    "pinned": [],
    "muted": [PRIVATE],
    "profiles": PROFILES,
    "profiles_max": 30,
    "all_scopes": ["all", "core", "coding", "personal"],
    "clients": [CLAUDE, MYSTERY],
}


PINNED_VIEW = {**VIEW, "pinned": [{**ENGINES, "pinned": True}]}


DRY = {"served": [{"block": "related", "items": [ENGINES]}], "trimmed": [], "chars": 420}


TRACED = {
    "calls": 3,
    "hits": [
        {**LINE, "tool": "keepfold_prime", "ts": HOURS3, "words": ["pipenv"]},
        {**ENGINES, "tool": "keepfold_find", "ts": HOURS3, "words": ["python", "setup"]},
        {"title": "a private page", "kind": "page", "tool": "keepfold_read", "ts": HOURS3},
        {**PROFILE, "tool": "keepfold_prime", "ts": HOURS3, "words": ["python"]},
    ],
}


COMPARED = {
    "a": {
        "served": [
            {"block": "preferences", "items": [RACING]},
            {"block": "related", "items": [ENGINES]},
        ],
        "trimmed": [],
        "chars": 640,
        "withheld": [],
    },
    "b": {
        "served": [{"block": "related", "items": [ENGINES]}],
        "trimmed": [{"block": "profile", "items": [PROFILE]}],
        "chars": 210,
        "withheld": ["coding", "personal"],
    },
}


EMPTY_VIEW = {**VIEW, "muted": [], "clients": []}


ONE = {**VIEW, "muted": [], "clients": [{**CLAUDE, "wide": None}]}


FULL = {**VIEW, "pinned": [{**LINE, "pinned": True}], "clients": [CLAUDE, MYSTERY, UNNAMED]}


READY_X = "!!document.querySelector('#s-xray .st-panel')"  # the first board: Pinned and muted, or No calls yet when nothing is pinned and no app has called


@pytest.fixture(autouse=True)
def _three_hours_ago_at_the_test():
    """The app counts a call's age against the clock at the test, not at import: in a suite that runs for over an hour, an import-time
    stamp would read "4 hours ago". Restamp the three-hour-old calls and hits in place, so every dict that holds them sees it."""
    ts = (datetime.now(UTC) - timedelta(hours=3)).strftime(TS)
    for d in (CALL, EMPTY_CALL, *TRACED["hits"]):
        d["ts"] = ts


def setup(view=None, *more, **routes) -> list[str]:
    """Init scripts for the What AI apps were told page: the stubbed answers, then the recorder."""
    init = [
        STUB,
        stub("/api/xray", view if view is not None else VIEW),
        stub("/api/job", {"job": None}),
    ]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(tmp_path, url, init, steps, **cfg) -> dict:
    out = run_page(
        tmp_path, url + "#xray", [READY, until(READY_X, 8000), *steps], init=init, limit=150, **cfg
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


def typ(sel: str, text: str) -> dict:
    """Type into a React field: the native setter, then an input event (a controlled field only listens to it)."""
    return ev(
        f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.focus(); Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e), 'value').set.call(e, {json.dumps(text)}); e.dispatchEvent(new Event('input', {{bubbles: true}})); return true; }})()"
    )


def enter(ctrl=False) -> dict:
    return {"op": "key", "key": "Enter", "code": "Enter", "vk": 13, "mod": 2 if ctrl else 0}


POSTS = "window.__posts"


BOARD = "[...document.querySelectorAll('#s-xray section.st-panel')].find((b) => b.querySelector('h2').textContent === %s)"


BTNS = "(e) => [...e.querySelectorAll('button')].map((b) => b.textContent)"


APP0 = "#xray-app-0"


TRIG = "#xray-app-0 .xcall:nth-of-type(%d) .xcall-trigger"
