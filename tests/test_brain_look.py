# ruff: noqa: E501, F811
"""The Brain's look (Appearance): the shape of a memory, the colour theme, the labels and the websites.

The default is the Brain's look before these choices: squares in Spectrum (the topics' own muted hues, the websites by category). The engine's colour
theme is read back from a real brain with a stem of websites."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from _web_dash_helpers import run as run_page
from test_web_dash_brain import demo, snap  # noqa: F401  (fixtures)

from keepfold import dashboard

BRAIN_JS = dashboard.ASSETS / "brain3d.js"
CSS = (Path(__file__).resolve().parent.parent / "web" / "src" / "dash" / "brain.css").read_text(
    encoding="utf-8"
)
JS = BRAIN_JS.read_text(encoding="utf-8")


def test_no_orange_theme_is_left_on_the_map_or_the_list():
    # the owner turned the Ember ramp down (23 Dec): Spectrum, the old look, is the default and the only coloured theme
    assert 'data-brain-tone="ember"' not in CSS and "const EMBER =" not in JS


def _node(body: str, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    script = tmp_path / "h.cjs"
    script.write_text(
        "globalThis.window = globalThis; require(process.argv[2]); const B = window.KeepfoldBrain;\n"
        + body,
        encoding="utf-8",
    )
    r = subprocess.run(
        [node, str(script), str(BRAIN_JS)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_the_engine_defaults_are_the_old_look_and_the_new_keys_are_in_every_preset(tmp_path):
    o = _node(
        r"""
const keys = B.STYLE_SCHEMA.map((s) => s.key), d = B.DEFAULT_STYLE;
console.log(JSON.stringify({ shape: d.shape, tone: d.tone, sites: d.sites, labels: d.labels,
  complete: B.PRESETS.every((p) => ['shape', 'tone', 'sites'].every((k) => k in p.style)),
  options: Object.fromEntries(B.STYLE_SCHEMA.filter((s) => ['shape', 'tone', 'labels'].includes(s.key)).map((s) => [s.key, s.options.map((x) => x[0])])) }));
""",
        tmp_path,
    )
    assert (o["shape"], o["tone"], o["sites"], o["labels"]) == ("dot", "spectrum", True, "atlas")
    assert o["complete"]
    assert o["options"] == {
        "shape": ["dot", "square"],
        "tone": ["spectrum", "white"],
        "labels": ["atlas", "clusters", "hover", "none"],
    }


# ---- a real brain with a stem of websites, in a real browser ----

SITES = [
    ("google.com", "search"),
    ("chess.com", "gaming"),
    ("youtube.com", "video"),
    ("leetcode.com", "learning"),
    ("example.org", "other"),
]


def with_sites(data):
    from keepfold.brainmap import stem

    rows = [
        {
            "site": s,
            "category": c,
            "visits": 200 - 17 * i,
            "days": ["2026-11-01", "2026-12-20"],
            "first": i,
            "hubs": [],
            "related": [],
        }
        for i, (s, c) in enumerate(SITES)
    ]
    placed: dict = {}
    stem.stem_order(rows, placed)
    sites = [
        {**r, "first_day": r["days"][0], "last_day": r["days"][-1], "private": False} for r in rows
    ]
    return {**data, "brain": stem.with_stem(data["brain"], sites, placed, len(rows))}


def _look(**kw):
    return (
        [f"localStorage.setItem('keepfold.brain.style', {json.dumps(json.dumps(kw))});"]
        if kw
        else []
    )


PROBE = """(() => { const b = document.querySelector('.brain-host').kfBrain;
  const sites = ['google.com', 'chess.com', 'example.org'].map((s) => b.nodeColour('site:' + s));
  const texts = [...document.querySelectorAll('.brain-host svg text')].map((t) => t.textContent);
  return { style: [b.style.shape, b.style.tone, b.style.labels, b.style.sites], sites, texts, mode: document.documentElement.dataset.brainTone }; })()"""


def _run(tmp_path, demo, **look):
    out = run_page(
        tmp_path,
        snap(tmp_path, with_sites(demo)),
        [
            {"op": "viewport", "w": 1280, "h": 800},
            {
                "op": "until",
                "js": "!!document.querySelector('.brain-host [role=application]')",
                "ms": 20000,
            },
            {"op": "wait", "ms": 1500},
            {"op": "eval", "as": "p", "js": PROBE},
        ],
        init=_look(**look),
    )
    assert out["errors"] == [] and out["csp"] == []
    return out["by"]["p"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_default_is_squares_in_spectrum_websites_keep_their_category_and_white_is_one_colour(
    tmp_path, demo
):
    spec = _run(
        tmp_path, demo
    )  # no stored choice: squares in Spectrum, the Brain's look before these choices
    assert spec["style"] == ["square", "spectrum", "atlas", True] and spec["mode"] == "spectrum"
    google, chess, other = spec["sites"]
    assert google != chess  # a category has its colour: that is the rule that tinted some websites
    assert other == [
        158,
        158,
        158,
    ]  # "other" and unknown categories are a plain grey (stem.site_color)
    stale = _run(
        tmp_path, demo, tone="ember"
    )  # a stored choice of the removed theme reads as the default
    assert stale["style"][1] == "spectrum" and stale["mode"] == "spectrum"
    white = _run(tmp_path, demo, tone="white")
    assert all(c == [246, 242, 234] for c in white["sites"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_shape_the_labels_and_the_websites_are_kept_and_obeyed(tmp_path, demo):
    dots = _run(tmp_path, demo, shape="dot")
    assert dots["style"][0] == "dot"
    names = _run(tmp_path, demo, labels="clusters")
    assert not any(t.endswith(".com") for t in names["texts"])  # no website names, topic names stay
    full = _run(tmp_path, demo)
    assert any(t.endswith(".com") for t in full["texts"])
    hidden = _run(tmp_path, demo, sites=False)
    assert hidden["style"][3] is False and not any(t.endswith(".com") for t in hidden["texts"])
