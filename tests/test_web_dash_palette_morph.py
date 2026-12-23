# ruff: noqa: E501, F811
"""G6: the dashboard's palette grows out of the sidebar's search pill too (the same morph.ts as the app's palette; test_web_palette_morph.py has the details).
The animations are frozen as they start and set to chosen times, so the numbers do not depend on how busy the machine is."""

import pytest
from _web_dash_helpers import (  # noqa: F401  (fixtures)
    READY,
    page,
    url,
)
from _web_shell_helpers import click, ev, run_page, until
from test_app import fakes  # noqa: F401  (a fixture)
from test_web_palette_morph import FREEZE, PILL, SAMPLE
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")

# the app palette's probes, pointed at the dashboard's box, input and scrim
DASH = (".apal-scrim", ".pal-scrim"), (".apal-input", ".pal-input"), (".apal", ".palette")


def _dash(js: str) -> str:
    for a, b in DASH:
        js = js.replace(a, b)
    return js


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dashboard_palette_grows_out_of_the_pill_and_never_overshoots(tmp_path, url):
    steps = [
        READY,
        ev(PILL),
        ev(_dash(FREEZE)),
        click(".ks-search"),
        until("!!document.querySelector('.pal-input')"),
        ev(_dash(SAMPLE)),
    ]
    out = run_page(tmp_path, url, steps, init=page(), width=1280, height=800)
    pill, rec = out["vals"][1], out["vals"][-1]
    first, last = rec[0], rec[-1]
    w, h = last[3], last[4]
    assert (
        abs(first[3] - pill[2]) < 1.5
        and abs(first[4] - pill[3]) < 1.5
        and abs(first[1] - pill[0]) < 1.5
        and abs(first[2] - pill[1]) < 1.5
    ), (first, pill)
    assert w > pill[2] * 1.5 and h > 150 and last[5] == 1
    assert all(f[3] <= w + 0.6 and f[4] <= h + 0.6 for f in rec), "overshoot"
    assert (
        max(
            ((f[3] - first[3]) / (w - first[3])) - ((f[4] - first[4]) / (h - first[4]))
            for f in rec[1:-1]
        )
        > 0.04
    ), "the width leads the height"
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0
