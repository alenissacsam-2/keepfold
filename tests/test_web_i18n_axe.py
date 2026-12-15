# ruff: noqa: E501, F811
"""G19 Q1 (done bar 7): the accessibility harness (axe, forced colours, more contrast, dark, reflow at 320 and
200 %, text spacing) on every app section and on the dashboard with the UI in Hindi. English passes the same
checks in test_web_shell.py and test_web_dash.py, so a problem here is the translation's: longer words, the
Indic line height, a label that lost its accessible name."""

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import SECTION_IDS, live, url  # noqa: F401  (fixtures)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]


@pytest.fixture
def hindi(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")


@pytest.mark.parametrize("section", SECTION_IDS)
def test_every_section_passes_the_accessibility_harness_in_hindi(tmp_path, url, hindi, section):
    report = check_a11y(
        f"{url}#{section}",
        tmp_path,
        ready_js="document.documentElement.lang === 'hi' && !!document.querySelector('main h1')",
    )
    assert report["problems"] == [], report["problems"]


def test_the_dashboard_passes_the_accessibility_harness_in_hindi(tmp_path, live, hindi):
    report = check_a11y(
        f"http://127.0.0.1:{live.port}/?t={live.token}",
        tmp_path,
        ready_js="document.documentElement.lang === 'hi' && !!document.querySelector('#view-home h1')",
    )
    assert report["problems"] == [], report["problems"]
