# ruff: noqa: F811
"""G4: an AI app's read in the 3 s poll's `reads` makes the open brain ring that page once (a
vermilion ring, engine `reading`), and the same (id, ts) on the next poll rings nothing. Reuses
test_web_dash_brain's demo vault, stub and harness; skipped without node 22+ or a Chromium."""

import json

import pytest
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import E, U, clean, run, url  # noqa: F401  (url: a fixture)
from test_web_dash_brain import BRAIN, CTL, READY, app, demo  # noqa: F401  (demo: a fixture)
from test_web_shell import until, wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
POLLS = "window.__calls.filter((c) => c === 'GET /api/home/version').length"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_read_rings_its_page_once_not_on_every_poll(tmp_path, url, demo):
    pid = demo["pages"][0]["id"]
    row = {"id": pid, "app": "Claude Desktop", "ts": "2026-12-17T12:00:00Z"}
    version = {"v": "v1", "private": False, "update": None, "reads": [row]}
    reads = f"window.__stub['/api/home/version'] = {json.dumps(version)};"
    out = run(
        tmp_path,
        url,
        [
            READY,
            U("mounted", BRAIN),
            E("before", f"{CTL}.reading"),
            {"op": "eval", "js": reads + " 1"},
            until(f"{CTL}.reading.length === 1", 8000),
            E("during", f"{CTL}.reading"),
            until(f"{CTL}.reading.length === 0", 6000),  # the two rings are over
            E("polls", POLLS),
            wait(3500),
            E("later", f"{CTL}.reading"),
            E("polls2", POLLS),
        ],
        init=app(demo),
    )
    v = out["by"]
    assert v["before"] == [] and v["during"] == [pid]
    assert v["polls2"] > v["polls"] and v["later"] == []  # polled again, the same read rang nothing
    clean(out)
