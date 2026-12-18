# ruff: noqa: E501, F811
"""The Brain view's sharpened look in a real browser: dust gyri and Quality, hover rays, hub callouts, the shared hover
card, the Memory lens. The harness and the demo data are test_web_dash_brain.py's."""

import os

import pytest
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import E, U, clean, run, url  # noqa: F401  (a fixture)
from test_web_dash_brain import (  # noqa: F401  (fixtures and steps)
    BRAIN,
    CTL,
    READY,
    app,
    demo,
    demo_stem,
    shots,
    tab,
)
from test_web_shell import wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
TO3D = [READY, U("b", BRAIN), tab("brain"), wait(800)]
SHOTS_ON = pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@SHOTS_ON
def test_screenshots_g5(tmp_path, url, demo, demo_stem):
    shots(
        tmp_path,
        url,
        demo,
        "g5-brain",
        TO3D + [wait(1200)],
        schemes=("light", "dark"),
        sizes=((1440, 900),),
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_quality_sets_the_dust_and_the_pixel_ratio_and_never_the_frame_rate(tmp_path, url, demo):
    """Low, Balanced and High draw 4.5k, 9k and 14k dust points (the stem has none in the demo); Balanced is the default
    and keeps the 1.5 ratio the engine always used; the Look form has a Quality choice with those three words."""
    q = f"{CTL}.quality"
    out = run(
        tmp_path,
        url,
        TO3D
        + [
            E("tier0", f"[{q}.tier, {q}.dust]"),
            E(
                "set_low",
                f"{CTL}.setStyle({{ quality: 'low' }}); [{q}.tier, {q}.dust, {q}.dpr <= 1]",
            ),
            E(
                "set_high",
                f"{CTL}.setStyle({{ quality: 'high' }}); [{q}.tier, {q}.dust, {q}.dpr <= 2]",
            ),
            E("bad", f"{CTL}.setStyle({{ quality: 'ultra' }}); {q}.tier"),
            E(
                "schema",
                "(() => { const f = window.KeepfoldBrain.STYLE_SCHEMA.find((x) => x.key === 'quality'); return [f.type, f.options.map((o) => o[1]), window.KeepfoldBrain.DEFAULT_STYLE.quality]; })()",
            ),
        ],
        init=app(demo),
    )
    v = out["by"]
    assert v["tier0"] == ["balanced", 9000]
    assert v["set_low"] == ["low", 4500, True]
    assert v["set_high"] == ["high", 14000, True]
    assert v["bad"] == "high"  # an unknown tier is ignored
    assert v["schema"] == ["choice", ["Low", "Balanced", "High"], "balanced"]
    clean(out)
