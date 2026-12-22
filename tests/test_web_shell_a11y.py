# ruff: noqa: E501, F811
"""The shared shell in the browser: axe over both entries, and the glass tiers (the sidebar, dock and tab bar are the only glass)."""

import pytest
from _web_dash_helpers import READY, STUB, URL, home_data, serve
from _web_shell_helpers import ev, run_page, wait
from a11y_harness import check_a11y
from test_app import call, fakes  # noqa: F401
from test_web_skeleton import live  # noqa: F401

pytestmark = pytest.mark.usefixtures("home", "fakes")

BLUR = "getComputedStyle(document.querySelector('.ks-side')).backdropFilter"
SOLID = "getComputedStyle(document.querySelector('.ks-side')).backgroundColor"


@pytest.mark.parametrize("hash_", ["#home", "#brain", "#study"])
@pytest.mark.parametrize("sky", ["day", "night"])
def test_the_dashboard_shell_has_no_axe_problem(live, tmp_path, hash_, sky):
    url = (URL % (live.port, live.token)) + f"&sky={sky}" + hash_
    r = check_a11y(
        url,
        tmp_path,
        ready_js="!!document.querySelector('#view-home h1')",
        init=[STUB, serve(home_data())],
    )
    assert r["problems"] == [], r["problems"]


@pytest.mark.parametrize("hash_", ["#chat", "#review", "#tonight", "#settings", "#settings/status"])
@pytest.mark.parametrize("sky", ["day", "night"])
def test_the_app_shell_has_no_axe_problem(live, tmp_path, hash_, sky):
    url = f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky={sky}" + hash_
    r = check_a11y(url, tmp_path, ready_js="!!document.querySelector('main h1')")
    assert r["problems"] == [], r["problems"]


@pytest.mark.parametrize(
    "feature",
    [
        {"name": "prefers-reduced-transparency", "value": "reduce"},
        {"name": "forced-colors", "value": "active"},
    ],
)
def test_reduced_transparency_and_forced_colors_get_the_solid_tier(live, tmp_path, feature):
    url = (URL % (live.port, live.token)) + "&sky=day#home"
    steps = [{"op": "media", "features": [feature]}, READY, wait(300), ev(BLUR), ev(SOLID)]
    out = run_page(tmp_path, url, steps, init=[STUB, serve(home_data())], width=1440, height=900)
    blur, solid = out["vals"][-2:]
    assert blur == "none", blur
    assert solid not in ("rgba(0, 0, 0, 0)", "transparent"), solid


def test_the_default_sidebar_is_glass(live, tmp_path):
    url = (URL % (live.port, live.token)) + "&sky=day#home"
    out = run_page(
        tmp_path,
        url,
        [READY, wait(300), ev(BLUR)],
        init=[STUB, serve(home_data())],
        width=1440,
        height=900,
    )
    assert out["vals"][-1] != "none"
