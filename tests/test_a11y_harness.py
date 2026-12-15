# ruff: noqa: E501  (the fixture pages and the pinned hash are long lines)
"""The accessibility harness: the vendored axe is the pinned file, and the harness catches known
failures (a control with no name, a box wider than a phone, clipped text)."""

import hashlib
import re

import pytest
from a11y_harness import AXE, check_a11y

BAD = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>bad</title></head><body>
<main><h1>Bad</h1><button id="icon"><svg width="16" height="16"></svg></button>
<div id="wide" style="width:600px;height:20px;background:#ccc">wide</div>
<div id="cut" style="width:40px;height:1em;overflow:hidden;white-space:nowrap">a long clipped sentence</div>
</main></body></html>"""
GOOD = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ok</title></head><body>
<main><h1>Fine</h1><p>Some text that wraps.</p><button>Save</button></main></body></html>"""


def test_the_vendored_axe_is_the_pinned_file():
    version = (AXE.parent / "VERSION").read_text(encoding="utf-8")
    assert re.search(r"^axe-core 4\.14\.1$", version, re.MULTILINE)
    assert (
        "sha512-FHfa+lmNjQZfJz1q8wKqIDwC6DExcHt/pkjNQb09a3NPjCKg2rhu5qb2S4r76ASyFNNtuFooJpZe37OgudVGtQ=="
        in version
    )
    assert (
        hashlib.sha512(AXE.read_bytes()).hexdigest() == re.search(r"sha512-hex (\w+)", version)[1]
    )
    assert "Mozilla Public License" in (AXE.parent / "LICENSE").read_text(encoding="utf-8")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_harness_reports_a_nameless_button_a_wide_box_and_clipped_text(tmp_path):
    f = tmp_path / "bad.html"
    f.write_text(BAD, encoding="utf-8")
    report = check_a11y(f.as_uri(), tmp_path)
    text = "\n".join(report["problems"])
    assert "axe button-name (critical)" in text and "#icon" in text
    assert "[reflow-320] horizontal scroll" in text and "[zoom-200] horizontal scroll" not in text
    assert "[reflow-320] clipped text in: div#cut" in text


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_harness_passes_a_clean_page(tmp_path):
    f = tmp_path / "good.html"
    f.write_text(GOOD, encoding="utf-8")
    report = check_a11y(f.as_uri(), tmp_path)
    assert report["problems"] == [], report["problems"]
    assert set(report["passes"]) == {
        "default",
        "forced-colors",
        "prefers-contrast",
        "dark",
        "reflow-320",
        "zoom-200",
        "text-spacing",
    }
