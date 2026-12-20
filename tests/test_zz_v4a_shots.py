# TEMPORARY: screenshots for the shell builder. Not committed.
import json
import os
from pathlib import Path

import pytest
from test_app import call, fakes  # noqa: F401
from test_web_dash import READY, STUB, URL, home_data, serve
from test_web_shell import run_page, until, wait
from test_web_skeleton import live  # noqa: F401

pytestmark = pytest.mark.usefixtures("home", "fakes")
OUT = Path(os.environ.get("SHOTS", "D:/tmp/pt/v4a-tmp/shots"))
OUT.mkdir(parents=True, exist_ok=True)
CASES = [
    ("desk", "student", "dawn", 1440, 900, "#home"),
    ("desk", "student", "day", 1440, 900, "#home"),
    ("desk", "student", "dusk", 1440, 900, "#home"),
    ("desk", "student", "night", 1440, 900, "#home"),
    ("desk", "memory", "day", 1440, 900, "#home"),
    ("desk", "memory", "night", 1440, 900, "#home"),
    ("phone", "student", "day", 390, 844, "#home"),
    ("phone", "student", "night", 390, 844, "#home"),
    ("phone", "memory", "day", 390, 844, "#home"),
    ("phone", "memory", "night", 390, 844, "#home"),
]
ONLY = os.environ.get("ONLY", "")


@pytest.mark.parametrize("kind,ed,sky,w,h,hash_", CASES)
def test_shot(live, tmp_path, kind, ed, sky, w, h, hash_):
    if ONLY and ONLY not in f"{kind}-{ed}-{sky}":
        pytest.skip("not asked")
    url = (URL % (live.port, live.token)) + f"&sky={sky}" + hash_
    data = home_data(edition="personal" if ed == "memory" else "student")
    name = f"{kind}-{ed}-{sky}.png"
    steps = [READY, wait(900), {"op": "shot", "path": str(OUT / name)}]
    mobile = kind == "phone"
    out = run_page(tmp_path, url, steps, init=[STUB, serve(data)], width=w, height=h, dpr=1)
    print(name, out.get("errors"))
