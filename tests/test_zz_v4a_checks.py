# TEMPORARY: a11y + media shots for the shell builder. Not committed.
import os
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import call, fakes  # noqa: F401
from test_web_dash import READY, STUB, URL, home_data, serve
from test_web_shell import run_page, wait
from test_web_skeleton import live  # noqa: F401

pytestmark = pytest.mark.usefixtures("home", "fakes")
OUT = Path("D:/tmp/pt/v4a-tmp/shots")


@pytest.mark.parametrize("hash_", ["#home", "#brain", "#study"])
@pytest.mark.parametrize("sky", ["day", "night"])
def test_axe_dash(live, tmp_path, hash_, sky):
    url = (URL % (live.port, live.token)) + f"&sky={sky}" + hash_
    r = check_a11y(url, tmp_path, ready_js="!!document.querySelector('#view-home h1')", init=[STUB, serve(home_data())])
    print(hash_, sky, r["problems"])
    assert r["problems"] == [], r["problems"]


@pytest.mark.parametrize("hash_", ["#chat", "#review", "#tonight", "#settings", "#settings/status"])
@pytest.mark.parametrize("sky", ["day", "night"])
def test_axe_app(live, tmp_path, hash_, sky):
    url = f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky={sky}" + hash_
    r = check_a11y(url, tmp_path, ready_js="!!document.querySelector('main h1')")
    print(hash_, sky, r["problems"])
    assert r["problems"] == [], r["problems"]


@pytest.mark.parametrize("media,name", [
    ([{"name": "prefers-reduced-transparency", "value": "reduce"}], "reduced-transparency"),
    ([{"name": "forced-colors", "value": "active"}], "forced-colors"),
    ([{"name": "prefers-reduced-motion", "value": "reduce"}], "reduced-motion"),
])
def test_media_shots(live, tmp_path, media, name):
    url = (URL % (live.port, live.token)) + "&sky=day#home"
    steps = [{"op": "media", "features": media}, READY, wait(900), {"op": "shot", "path": str(OUT / f"desk-{name}.png")}]
    out = run_page(tmp_path, url, steps, init=[STUB, serve(home_data())], width=1440, height=900)
    print(name, out["errors"])
