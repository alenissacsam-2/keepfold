# ruff: noqa: E501, F811
"""The Brain view's sharpened look in a real browser: dust gyri and Quality, hover rays, hub callouts, the shared hover
card, the Memory lens. The harness and the demo data are test_web_dash_brain.py's."""

import json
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
    both = {"schemes": ("light", "dark"), "sizes": ((1440, 900),)}
    shots(tmp_path, url, demo, "g5-brain", TO3D + [wait(1200)], **both)
    hover = [E("hover", _point_at(_hub(demo)["id"])), wait(600)]
    shots(tmp_path, url, demo, "g5-rays", TO3D + hover, **both)
    press_r = [E("r", f"({STAGE_KEY})('r')"), U("memory", f"{CTL}.mode === 'memory'"), wait(900)]
    shots(
        tmp_path,
        url,
        demo,
        "g5-memory",
        TO3D + press_r,
        schemes=("light", "dark"),
        sizes=((1440, 1250),),
    )
    near = [E("hover", f"{CTL}.hoverId('loops'); 1"), wait(300)]
    shots(tmp_path, url, demo, "g5-phone", TO3D + near, schemes=("dark",), sizes=((390, 844),))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_quality_sets_the_dust_and_the_pixel_ratio_and_never_the_frame_rate(tmp_path, url, demo):
    """Low, Balanced and High draw 8k, 22k and 40k dust points (the stem has none in the demo); Balanced is the default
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
    assert v["tier0"] == ["balanced", 22000]
    assert v["set_low"] == ["low", 8000, True]
    assert v["set_high"] == ["high", 40000, True]
    assert v["bad"] == "high"  # an unknown tier is ignored
    assert v["schema"] == ["choice", ["Low", "Balanced", "High"], "balanced"]
    clean(out)


def _linked(demo, page_id: str) -> list[str]:
    """The brain's pages a page links to or is linked from, sorted (a link is undirected on the map)."""
    ids = set(demo["brain"]["nodes"]["ids"])
    out = {x for p in demo["pages"] if p["id"] == page_id for x in p["links"]}
    out |= {p["id"] for p in demo["pages"] if page_id in p["links"]}
    return sorted((out & ids) - {page_id})


def _hub(demo) -> dict:
    """The demo page with the most linked pages the brain has."""
    ids = set(demo["brain"]["nodes"]["ids"])
    return max(
        (p for p in demo["pages"] if p["id"] in ids), key=lambda p: len(_linked(demo, p["id"]))
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hover_rays_name_the_page_and_its_links_and_let_go_fast(tmp_path, url, demo):
    """Pointing at a page draws its links as rays: the engine reports the page, then its links (and only known pages);
    leaving restores the view (no rays) within 150 ms of the pointer's last move."""
    hub = _hub(demo)
    want = _linked(demo, hub["id"])
    assert want
    pointer = (
        "(async () => { const b = document.querySelector('.brain-host').kfBrain, box = document.querySelector('.brain-host [role=application]');"
        "  const r = box.getBoundingClientRect(), s = b.screenOf(HUB_ID);"
        "  const mv = (x, y) => box.dispatchEvent(new PointerEvent('pointermove', { pointerId: 3, clientX: r.left + x, clientY: r.top + y, bubbles: true, pointerType: 'mouse' }));"
        "  const wait = async (f, ms) => { const t0 = performance.now(); while (!f() && performance.now() - t0 < ms) await new Promise((q) => setTimeout(q, 5)); return performance.now() - t0; };"
        "  let on = [], inMs = 0; const outs = [];"
        "  for (let k = 0; k < 3; k++) {"  # a loaded machine can stall one round: the best of three
        "    mv(s.x, s.y); inMs = await wait(() => b.rays.length > 0, 3000); on = b.rays.slice();"
        "    mv(2, 2); outs.push(await wait(() => b.rays.length === 0, 3000)); }"
        "  return { on, inMs, outMs: Math.min(...outs), off: b.rays.slice() }; })()"
    ).replace("HUB_ID", json.dumps(hub["id"]))
    out = run(
        tmp_path,
        url,
        TO3D
        + [
            E("none", f"{CTL}.rays"),
            E("hover", f"{CTL}.hoverId({json.dumps(hub['id'])}); {CTL}.rays"),
            E("clear", f"{CTL}.hoverId(null); {CTL}.rays"),
            E("pointer", pointer),
        ],
        init=app(demo),
    )
    v = out["by"]
    assert v["none"] == [] and v["clear"] == []
    assert v["hover"][0] == hub["id"] and sorted(v["hover"][1:]) == want
    p = v["pointer"]
    assert p["on"][0] == hub["id"] and p["off"] == []
    assert p["outMs"] <= 150, p
    clean(out)


PRESS = (
    "(() => { const box = document.querySelector('.brain-host [role=application]'), r = box.getBoundingClientRect();"
    " const x = r.left + r.width / 2 + (('TYPE' === 'pointermove') ? 8 : 0), y = r.top + r.height / 2;"
    " box.dispatchEvent(new PointerEvent('TYPE', { pointerId: 5, clientX: x, clientY: y, button: 0, bubbles: true, pointerType: 'mouse' })); return 1; })()"
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hub_callouts_name_the_top_hubs_as_text_within_the_cap(tmp_path, url, demo):
    """At the overview the top hubs of each topic carry their title as text (a title with markup shows literally and
    clipped at 40 characters), at most 12 in all; hovering a page hides them (its own title shows); a phone shows none
    until a page is pointed at, then only the ones near it."""
    data = json.loads(json.dumps(demo))
    for p in data["pages"]:
        p["title"] = "<b>x</b> " + p["title"] + " and a long tail " * 4
    plates = (
        "[...document.querySelectorAll('.brain-host [role=application] svg text')]"
        ".filter((t) => t.parentElement.style.display !== 'none' && t.textContent.includes('<b>x</b>')).map((t) => t.textContent)"
    )
    out = run(
        tmp_path,
        url,
        TO3D
        + [
            wait(600),
            E("callouts", f"{CTL}.callouts"),
            E("plates", plates),
            E("markup", "!!document.querySelector('.brain-host [role=application] svg b')"),
            E("hover", f"{CTL}.hoverId({CTL}.callouts[0]); 1"),
            wait(300),
            E("while_hover", f"{CTL}.callouts"),
            E("clear", f"{CTL}.hoverId(null); 1"),
            wait(300),
            E("again", f"{CTL}.callouts.length"),
            E("press", PRESS.replace("TYPE", "pointerdown")),
            E("drag", PRESS.replace("TYPE", "pointermove")),
            wait(300),
            E("turning", f"{CTL}.callouts"),
            E("release", PRESS.replace("TYPE", "pointerup")),
            wait(900),
            E("settled", f"{CTL}.callouts.length"),
        ],
        init=app(data),
    )
    v = out["by"]
    assert (
        v["again"] > 0 and v["turning"] == [] and v["settled"] > 0
    )  # they step aside while the view turns
    assert 1 <= len(v["callouts"]) <= 12
    assert v["plates"] and all(len(t) <= 40 and t.startswith("<b>x</b> ") for t in v["plates"])
    assert v["markup"] is False and v["while_hover"] == []
    clean(out)
    phone = run(
        tmp_path,
        url,
        TO3D
        + [
            {"op": "viewport", "w": 390, "h": 800},
            wait(900),
            E("quiet", f"{CTL}.callouts"),
            E("hover", f"{CTL}.hoverId({CTL}.node('loops') ? 'loops' : null); 1"),
            wait(300),
            E("near", f"{CTL}.callouts"),
        ],
        init=app(data),
    )
    w = phone["by"]
    assert w["quiet"] == [] and len(w["near"]) <= 12
    clean(phone)


def _point_at(page_id: str) -> str:
    """JS that moves the pointer over a page in the brain's box (a real pointermove), then waits for the card."""
    return (
        "(async () => { const b = document.querySelector('.brain-host').kfBrain, box = document.querySelector('.brain-host [role=application]');"
        "  const r = box.getBoundingClientRect(), s = b.screenOf(PAGE);"
        "  box.dispatchEvent(new PointerEvent('pointermove', { pointerId: 3, clientX: r.left + s.x, clientY: r.top + s.y, bubbles: true, pointerType: 'mouse' }));"
        "  for (const t0 = performance.now(); !document.querySelector('.brain-tip') && performance.now() - t0 < 3000;) await new Promise((q) => setTimeout(q, 20));"
        "  return 1; })()"
    ).replace("PAGE", json.dumps(page_id))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_hover_card_is_text_with_links_last_touched_state_and_next_review(tmp_path, url, demo):
    """The card of a pointed-at concept: its title as text (markup shows literally), its topic, its links, "Last touched
    3 days ago" (a fold over its own date), its state as glyph and word, its next review; it sits inside the stage and
    is hidden from assistive tech (the brain's live line names a chosen page)."""
    data = json.loads(json.dumps(demo))
    ids = set(data["brain"]["nodes"]["ids"])
    node = next(
        n
        for n in data["graph"]["nodes"]
        if n["kind"] == "concept" and n["id"] in ids and n["state"]
    )
    page = next(p for p in data["pages"] if p["id"] == node["id"])
    page["title"] = "<b>x</b> card"
    page["updated"] = page["date"] = "2026-12-15"
    data["day"] = "2026-12-18"
    node["next_due"] = "2026-12-30"
    card = (
        "(() => { const c = document.querySelector('.brain-tip'), s = c.offsetParent.getBoundingClientRect(), r = c.getBoundingClientRect();"
        " return { title: c.querySelector('b').textContent, kids: c.querySelector('b').children.length, text: c.textContent,"
        " hidden: c.getAttribute('aria-hidden'), glyph: !!c.querySelector('.state svg'),"
        " inside: r.left >= s.left && r.right <= s.right && r.top >= s.top && r.bottom <= s.bottom }; })()"
    )
    out = run(
        tmp_path,
        url,
        TO3D + [E("point", _point_at(page["id"])), wait(200), E("card", card)],
        init=app(data),
    )
    c = out["by"]["card"]
    assert c["title"] == "<b>x</b> card" and c["kids"] == 0 and c["hidden"] == "true"
    assert "3 days ago" in c["text"] and "30 Dec 2026" in c["text"] and "link" in c["text"]
    assert c["glyph"] and c["inside"]
    clean(out)


STAGE_KEY = (
    "(k) => { const box = document.querySelector('.brain-host [role=application]'); box.focus();"
    " box.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true })); return 1; }"
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_memory_lens_key_r_toolbar_legend_and_brightness(tmp_path, url, demo):
    """R switches to Memory and A back; its button sits in the Brain mode group with the others (aria-pressed); a concept
    glows by its r (fresh brighter than fading), a concept without r is a hollow neutral ring, other pages step back; the
    legend says fresh and fading."""
    data = json.loads(json.dumps(demo))
    ids = set(data["brain"]["nodes"]["ids"])
    nodes = [n for n in data["graph"]["nodes"] if n["kind"] == "concept" and n["id"] in ids]
    assert len(nodes) >= 3
    fresh, fading, none = nodes[:3]
    fresh["r"], fading["r"] = 0.95, 0.3
    none.pop("r", None)
    other = next(p["id"] for p in data["pages"] if p["kind"] != "concept" and p["id"] in ids)
    drawn = ", ".join(
        f"{CTL}.paint({json.dumps(i)})" for i in (fresh["id"], fading["id"], none["id"], other)
    )
    group = (
        "(() => { const g = document.querySelector('#brain-tools [data-mode]').parentElement;"
        " return [g.getAttribute('aria-label'), [...g.querySelectorAll('[data-mode]')].map((b) => [b.dataset.mode, b.textContent.trim(), b.getAttribute('aria-pressed'), b.getAttribute('aria-keyshortcuts')])]; })()"
    )
    out = run(
        tmp_path,
        url,
        TO3D
        + [
            E("group0", group),
            E("press_r", f"({STAGE_KEY})('r')"),
            U("memory", f"{CTL}.mode === 'memory'"),
            wait(500),
            E("group1", group),
            E("drawn", f"[{drawn}]"),
            E(
                "legend_open",
                "document.querySelector('#legend-toggle').getAttribute('aria-expanded')",
            ),
            E("press_a", f"({STAGE_KEY})('a')"),
            U("activity", f"{CTL}.mode === 'activity'"),
        ],
        init=app(data),
    )
    v = out["by"]
    modes = [m[0] for m in v["group0"][1]]
    assert modes == ["activity", "mastery", "growth", "memory"] and v["group0"][0] == "Brain mode"
    assert [m[1] for m in v["group0"][1]][-1] == "Memory" and v["group0"][1][-1][3] == "R"
    assert [m[2] for m in v["group1"][1]] == ["false", "false", "false", "true"]
    fr, fa, no, ot = v["drawn"]
    light = lambda d: max(d["c"]) * d["a"]  # noqa: E731
    assert light(fr) > light(fa) > 0 and fr["hollow"] == 0 and fa["hollow"] == 0
    assert no["hollow"] == 255 and ot["hollow"] == 0 and ot["a"] < fr["a"]
    clean(out)
    legend = run(
        tmp_path,
        url,
        TO3D
        + [
            E("open", "document.querySelector('#legend-toggle').click(); 1"),
            E("press_r", f"({STAGE_KEY})('r')"),
            U("memory", f"{CTL}.mode === 'memory'"),
            wait(300),
            E("text", "document.querySelector('#legend').textContent"),
        ],
        init=app(data),
    )
    text = legend["by"]["text"]
    assert "Fresh" in text and "Fading" in text and "No review yet" in text
    clean(legend)
