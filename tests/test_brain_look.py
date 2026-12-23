# ruff: noqa: E501, F811
"""The Brain's look (Appearance): the shape of a memory, the colour theme, the labels and the websites.

The ramp of the Ember theme is data in two places (brain3d.js for the 3D stage, brain.css for the map and the List); here they are held to each other and to the
dataviz validator's ordinal rules (one hue, lightness steps of 0.06 and over, contrast on the stage and the card), and its hue is held away from the
vermilion of memory moving. The engine's colour theme is then read back from a real brain with a stem of websites."""

import json
import math
import re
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
HEX = re.compile(r"#[0-9a-fA-F]{6}")


def _lin(v):
    v /= 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def _oklch(h):
    r, g, b = (_lin(int(h[i : i + 2], 16)) for i in (1, 3, 5))
    lc = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    L = 0.2104542553 * lc + 0.793617785 * m - 0.0040720468 * s
    a = 1.9779984951 * lc - 2.428592205 * m + 0.4505937099 * s
    bb = 0.0259040371 * lc + 0.7827717662 * m - 0.808675766 * s
    return L, math.hypot(a, bb), math.degrees(math.atan2(bb, a)) % 360


def _ratio(a, b):
    def lum(h):
        r, g, bl = (_lin(int(h[i : i + 2], 16)) for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * bl

    x, y = lum(a), lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def _ember_js():
    return HEX.findall(re.search(r"const EMBER = \[([^\]]*)\]", JS).group(1))


def _step_of_slot():
    return json.loads(re.search(r"const EMBER_STEP = (\[[^\]]*\])", JS).group(1))


def _css_slots(selector_start):
    line = next(x for x in CSS.splitlines() if x.startswith(selector_start))
    return {int(n): h for n, h in re.findall(r"--bk-c(\d): (#[0-9a-f]{6})", line)}


def test_the_ember_ramp_passes_the_ordinal_rules_on_the_stage_and_the_card():
    ramp = _ember_js()
    assert len(ramp) == 8
    lch = [_oklch(h) for h in ramp]
    # one hue, monotone lightness from dark to light, steps of 0.06 and over (the validator's ordinal rules)
    assert max(c[2] for c in lch) - min(c[2] for c in lch) < 30
    assert all(b[0] - a[0] >= 0.06 - 1e-3 for a, b in zip(lch, lch[1:], strict=False))
    for stage in ("#111014", "#070b16", "#09080c"):
        assert min(_ratio(h, stage) for h in ramp) >= 3.0, stage
    # the day ramp of the List: the same hue, on the card
    day = [
        _css_slots('html[data-brain-tone="ember"] .bk[data-view="list"]')[k] for k in range(1, 9)
    ]
    order = sorted(day, key=lambda h: _oklch(h)[0])
    dl = [_oklch(h)[0] for h in order]
    assert all(b - a >= 0.06 - 1e-3 for a, b in zip(dl, dl[1:], strict=False))
    assert min(_ratio(h, "#fffdfb") for h in day) >= 2.0


def test_ember_stays_clearly_away_from_the_vermilion_of_memory_moving():
    for h in (*_ember_js(), "#fdf7e0"):
        _, c, hue = _oklch(h)
        if c > 0.05:  # a cream has hardly any hue to confuse
            assert abs(hue - _oklch("#ff7a57")[2]) >= 30, h


def test_the_map_and_the_list_use_the_same_slots_as_the_3d_stage():
    ramp, step = _ember_js(), _step_of_slot()
    night = _css_slots('html[data-brain-tone="ember"] .bk {')
    for slot in range(1, 9):
        assert night[slot] == ramp[step[slot - 1]], slot
    # the night List (a dark sky or a dark theme) takes the night values again
    dark = _css_slots('html[data-brain-tone="ember"][data-sky="night"]')
    assert dark == night
    # touching topics are far apart in slot distance (colours.py SLOT_DE): those the ramp puts within two steps of each other must be close in hue, so they never touch
    from keepfold.brainmap import colours

    far = [(a, b) for a in range(8) for b in range(a + 1, 8) if colours.SLOT_DE[a][b] >= 12]
    assert far and all(abs(step[a] - step[b]) >= 2 for a, b in far)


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
        "tone": ["ember", "spectrum", "white"],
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
def test_ember_whitens_the_websites_spectrum_keeps_their_category_and_white_is_one_colour(
    tmp_path, demo
):
    ember = _run(tmp_path, demo)  # no stored choice: the app's default is Ember
    assert ember["style"] == ["dot", "ember", "atlas", True] and ember["mode"] == "ember"
    assert all(
        c == [244, 238, 224] for c in ember["sites"]
    )  # white with a breath of warmth, whatever the category
    spec = _run(tmp_path, demo, tone="spectrum")
    assert spec["style"][1] == "spectrum" and spec["mode"] == "spectrum"
    google, chess, other = spec["sites"]
    assert google != chess  # a category has its colour: that is the rule that tinted some websites
    assert other == [
        158,
        158,
        158,
    ]  # "other" and unknown categories are a plain grey (stem.site_color)
    white = _run(tmp_path, demo, tone="white")
    assert all(c == [246, 242, 234] for c in white["sites"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_shape_the_labels_and_the_websites_are_kept_and_obeyed(tmp_path, demo):
    sq = _run(tmp_path, demo, shape="square")
    assert sq["style"][0] == "square"
    names = _run(tmp_path, demo, labels="clusters")
    assert not any(t.endswith(".com") for t in names["texts"])  # no website names, topic names stay
    full = _run(tmp_path, demo)
    assert any(t.endswith(".com") for t in full["texts"])
    hidden = _run(tmp_path, demo, sites=False)
    assert hidden["style"][3] is False and not any(t.endswith(".com") for t in hidden["texts"])
