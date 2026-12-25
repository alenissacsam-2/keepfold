# ruff: noqa: E501, F811
"""The Brain's 3D engine across a Home data delta (web/src/dash/store.ts sameScene, Stage3D.tsx): a delta that brings a new kept page and a blob that
draws the same scene keeps the engine and its canvas, a blob that draws another scene makes a new one. Skipped without node 22+ or a Chromium browser."""

import copy
import json

import pytest
from _web_dash_helpers import E, run, url  # noqa: F401  (a fixture)
from test_web_dash_brain import app, big, demo, go  # noqa: F401  (fixtures)
from test_web_skeleton import live  # noqa: F401  (a fixture)

HOST = "document.querySelector('.brain-host')"
READY = [
    {"op": "until", "js": f"!!{HOST} && !!{HOST}.kfBrain", "ms": 30000},
    {"op": "wait", "ms": 600},
]


def _delta(v: str, big: dict, blob: dict) -> str:
    new = {
        "id": "x/new",
        "title": "Just kept",
        "kind": "note",
        "cluster": None,
        "summary": None,
        "body": "",
        "tags": [],
        "props": {},
        "links": [],
    }
    order = [p["id"] for p in big["pages"]] + ["x/new"]
    d = {
        "v": v,
        "full": False,
        "sections": {},
        "pages": {"upsert": [new], "removed": [], "order": order},
        "brain": {"blob": blob},
    }
    return f"window.__stub['/api/home/version'] = {{ v: '{v}', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(d)}; 1"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_an_unchanged_blob_in_a_delta_keeps_the_engine_and_a_changed_one_makes_a_new_one(
    tmp_path, url, big
):
    same = copy.deepcopy(big["brain"])
    other = {**copy.deepcopy(big["brain"]), "legend": "a changed scene"}
    out = run(
        tmp_path,
        go(url),
        [
            *READY,
            E(
                "mark",
                f"window.__eng = {HOST}.kfBrain; window.__canvas = {HOST}.querySelector('canvas'); 1",
            ),
            E("flip1", _delta("v2", big, same)),
            {
                "op": "until",
                "js": "window.__calls.some((c) => c.includes('/delta?since=v1'))",
                "ms": 10000,
            },
            {"op": "wait", "ms": 800},
            E(
                "kept",
                f"[{HOST}.kfBrain === window.__eng, {HOST}.querySelector('canvas') === window.__canvas]",
            ),
            E("flip2", _delta("v3", big, other)),
            {"op": "until", "js": f"{HOST}.kfBrain !== window.__eng", "ms": 10000},
            E("made", f"!!{HOST}.kfBrain"),
        ],
        init=app(big),
    )
    v = out["by"]
    assert v["kept"] == [True, True] and v["made"] is True
    assert out["errors"] == []
