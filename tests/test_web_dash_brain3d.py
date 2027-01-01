# ruff: noqa: E501, F811
"""The Brain page's 3D stage (web/src/dash/brain/Stage3D.tsx and the engine, brain3d.js, bundled into dash.js): the page opens on the
brain, the view switch offers Brain, Galaxy and List, the galaxy is the same engine in its other look, the key's chips and the due chip
are switches, a pick on the stage opens the card, the zoom buttons are 44 px, and the snapshot runs under the hash CSP with no request.
Skipped without node 22+ or a Chromium browser; under reduced motion the 3D stage still shows, with no flights (tests/test_brain_peel.py); the map shows only where WebGL2 is missing."""

import json
import os
from pathlib import Path

import pytest
from _web_dash_helpers import run
from test_web_dash_brain import A, big, demo, snap  # noqa: F401  (fixtures)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_brain_opens_on_the_3d_stage_and_the_switch_the_chips_and_the_zoom_buttons_work(
    tmp_path, big
):
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            {
                "op": "until",
                "js": "!!document.querySelector('.brain-host [role=application]')",
                "ms": 20000,
            },
            {
                "op": "eval",
                "js": "(async () => { await new Promise((r) => setTimeout(r, 400)); return 1; })()",
                "as": "wait",
            },
            {
                "op": "eval",
                "as": "start",
                "js": "(() => { const b = document.querySelector('.brain-host').kfBrain; return [b.renderer, b.view(), [...document.querySelectorAll('.bk-seg [role=radio]')].map((e) => e.textContent + ':' + e.getAttribute('aria-checked')), !!document.querySelector('.bk-map')]; })()",
            },
            {"op": "click", "sel": ".bk-seg [data-id=galaxy]"},
            {"op": "wait", "ms": 600},
            {
                "op": "eval",
                "as": "galaxy",
                "js": "document.querySelector('.brain-host').kfBrain.view()",
            },
            {
                "op": "eval",
                "as": "chips",
                "js": "(() => { const k = [...document.querySelectorAll('.bk-legend .bk-key')]; return [k.map((e) => e.textContent), k.map((e) => e.getAttribute('aria-pressed'))]; })()",
            },
            {"op": "click", "sel": ".bk-due"},
            {"op": "wait", "ms": 200},
            {
                "op": "eval",
                "as": "due",
                "js": "[document.querySelector('.bk-due').getAttribute('aria-pressed'), document.querySelector('.bk-legend .bk-key:nth-child(3)').getAttribute('aria-pressed')]",
            },
            {
                "op": "eval",
                "as": "zoom",
                "js": "[...document.querySelectorAll('.bk-zoom button')].map((b) => { const r = b.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })",
            },
            {
                "op": "eval",
                "as": "filter",
                "js": "[document.querySelector('#bk-filter').placeholder, !!document.querySelector('.bk-filter kbd')]",
            },
            {"op": "click", "sel": ".bk-seg [data-id=list]"},
            {"op": "wait", "ms": 300},
            {
                "op": "eval",
                "as": "list",
                "js": "[!!document.querySelector('.bk-table'), document.querySelector('.bk-stage3d').hidden]",
            },
            {"op": "eval", "as": "calls", "js": "window.__calls || []"},
        ],
    )
    v = out["by"]
    assert v["start"][0] == "webgl2" and v["start"][1] == "brain" and v["start"][3] is False
    assert v["start"][2] == ["Brain:true", "Galaxy:false", "List:false"]
    assert v["galaxy"] == "galaxy"  # the same engine, its other look
    assert v["chips"][0] == ["Kept in the last hour", "Due", "Sites"] and v["chips"][1] == [
        "false",
        "false",
        "false",
    ]
    assert v["due"] == ["true", "true"]  # the top bar's chip and the key's are the one layer
    assert all(w >= 44 and h >= 44 for w, h in v["zoom"])
    assert v["filter"] == ["Filter the map…", False]
    assert v["list"] == [True, True]  # the stage waits, hidden, for the way back
    assert (
        out["errors"] == [] and out["csp"] == [] and out["styles"] == 1
    )  # the one <style> is the snapshot's own


# ---- the stage's options: the full view (E, Esc), the Memory lens (R) and the look quality ----

SHOTS = os.environ.get(
    "KEEPFOLD_SHOTS"
)  # a folder: the test then saves the two pictures of the options on


def _shot(name: str) -> list:
    return [{"op": "shot", "path": str(Path(SHOTS) / name)}] if SHOTS else []


def _keydown(k: str) -> dict:
    """A key as the page sees it, from the body (a real press with focus on nothing in particular)."""
    return {
        "op": "eval",
        "js": f"(() => {{ document.body.focus(); const e = new KeyboardEvent('keydown', {{ key: {k!r}, bubbles: true, cancelable: true }}); document.body.dispatchEvent(e); return e.defaultPrevented; }})()",
    }


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_e_fills_the_window_esc_leaves_r_lights_the_memories_and_the_look_quality_is_kept(
    tmp_path, big
):
    brain = "document.querySelector('.brain-host').kfBrain"
    state = f"""(() => {{ const r = document.querySelector('.bk-stage3d').getBoundingClientRect(), b = [...document.querySelectorAll('.bk-hbtn, .bk-rail [aria-keyshortcuts=E]')];  // the lens (the bar) and the full view (the dock's one button)
      return {{ full: document.querySelector('#brain-stage').hasAttribute('data-full'), w: Math.round(r.width), left: Math.round(r.left), top: Math.round(r.top), win: innerWidth,
        chips: b.map((e) => [e.getAttribute('aria-label'), e.getAttribute('aria-pressed')]), inert: document.querySelector('.ks-chrome').inert, mode: {brain}.mode, tier: {brain}.quality.tier,
        title: !!document.querySelector('.bk-top') && getComputedStyle(document.querySelector('.bk-top')).display }}; }})()"""
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            {
                "op": "until",
                "js": "!!document.querySelector('.brain-host [role=application]')",
                "ms": 20000,
            },
            {"op": "wait", "ms": 500},
            {"op": "eval", "as": "start", "js": state},
            {
                "op": "eval",
                "as": "sizes",
                "js": "[...document.querySelectorAll('.bk-hbtn, .bk-look-btn')].map((e) => { const r = e.getBoundingClientRect(); return [e.getAttribute('aria-label') || e.textContent, Math.round(r.height), Math.round(r.width)]; })",
            },
            {"op": "click", "sel": ".bk-look-btn"},
            {"op": "wait", "ms": 400},
            {
                "op": "eval",
                "as": "seg",
                "js": "[...document.querySelectorAll('.bk-look-pop [data-row=quality] [role=radio]')].map((e) => e.textContent + ':' + e.getAttribute('aria-checked'))",
            },
            {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
            {"op": "wait", "ms": 300},
            # E, from the body: the stage fills the window
            _keydown("e"),
            {"op": "wait", "ms": 500},
            {"op": "eval", "as": "full", "js": state},
            *_shot("brx-full-view.png"),
            # Esc leaves
            {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
            {"op": "wait", "ms": 300},
            {"op": "eval", "as": "left", "js": state},
            # the chip does the same, and E from the chip's own focus leaves it
            {"op": "click", "sel": ".bk-rail [aria-keyshortcuts=E]"},
            {"op": "wait", "ms": 300},
            {"op": "eval", "as": "chip_full", "js": state},
            _keydown("E"),
            {"op": "wait", "ms": 300},
            {"op": "eval", "as": "chip_left", "js": state},
            # R: the Memory lens on, then off
            _keydown("r"),
            {"op": "wait", "ms": 400},
            {"op": "eval", "as": "lens", "js": state},
            {
                "op": "eval",
                "as": "legend",
                "js": "document.querySelector('.bk-key-note').textContent",
            },
            *_shot("brx-memory-lens.png"),
            _keydown("r"),
            {"op": "wait", "ms": 300},
            {"op": "eval", "as": "lens_off", "js": state},
            # typing in the filter: E and R are letters there
            {
                "op": "eval",
                "as": "typing",
                "js": "(() => { const i = document.querySelector('#bk-filter'); i.focus(); const e = new KeyboardEvent('keydown', { key: 'e', bubbles: true, cancelable: true }); i.dispatchEvent(e); const r = new KeyboardEvent('keydown', { key: 'r', bubbles: true, cancelable: true }); i.dispatchEvent(r); return [e.defaultPrevented, r.defaultPrevented, document.querySelector('#brain-stage').hasAttribute('data-full')]; })()",
            },
            # the look quality: High, kept under the old Look panel's key; Balanced removes it
            {"op": "click", "sel": ".bk-look-btn"},
            {"op": "wait", "ms": 400},
            {"op": "click", "sel": ".bk-look-pop [data-id=high]"},
            {"op": "wait", "ms": 500},
            {
                "op": "eval",
                "as": "high",
                "js": f"[{brain}.quality.tier, localStorage.getItem('keepfold.brain.style')]",
            },
            {"op": "click", "sel": ".bk-look-pop [data-id=balanced]"},
            {"op": "wait", "ms": 300},
            {
                "op": "eval",
                "as": "balanced",
                "js": f"[{brain}.quality.tier, localStorage.getItem('keepfold.brain.style')]",
            },
            {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
            {"op": "wait", "ms": 300},
            # the List has no stage: the keys do nothing there, and a full view is left when the view changes
            {"op": "click", "sel": ".bk-rail [aria-keyshortcuts=E]"},
            {"op": "wait", "ms": 200},
            {"op": "click", "sel": ".bk-seg [data-id=list]"},
            {"op": "wait", "ms": 300},
            _keydown("e"),
            {"op": "wait", "ms": 200},
            {
                "op": "eval",
                "as": "list",
                "js": "[document.querySelector('#brain-stage').hasAttribute('data-full'), document.querySelector('.ks-chrome').inert]",
            },
        ],
    )
    v = out["by"]
    assert (
        v["start"]["full"] is False
        and v["start"]["mode"] == "activity"
        and v["start"]["tier"] == "balanced"
    )
    assert v["start"]["chips"] == [["Memory lens", "false"], ["Full view", "false"]]
    assert all(h >= 44 and w >= 44 for _, h, w in v["sizes"]), v["sizes"]
    assert v["seg"] == ["Low:false", "Balanced:true", "High:false"]
    f = v["full"]
    assert f["full"] is True and f["inert"] is True and f["top"] == 0 and f["left"] == 0
    assert (
        f["w"] == f["win"] and f["title"] == "none"
    )  # the stage is the whole window, the title and filter step away
    assert f["chips"][1] == ["Full view", "true"]
    lf = v["left"]
    assert lf["full"] is False and lf["inert"] is False and lf["left"] > 0 and lf["w"] < lf["win"]
    assert v["chip_full"]["full"] is True and v["chip_left"]["full"] is False
    assert v["lens"]["mode"] == "memory" and v["lens"]["chips"][0] == ["Memory lens", "true"]
    assert v["legend"].startswith("A concept glows by how well it is remembered today")
    assert v["lens_off"]["mode"] == "activity" and v["lens_off"]["chips"][0][1] == "false"
    assert v["typing"] == [False, False, False]  # a letter typed in a field is a letter
    assert v["high"] == ["high", '{"quality":"high"}'] and v["balanced"] == ["balanced", None]
    assert v["list"] == [False, False]
    assert out["errors"] == [] and out["csp"] == []


# ---- the review's fixes (W3): the List on the day, the galaxy's names, the 3D hues ----

BRAIN_UP = {
    "op": "until",
    "js": "!!document.querySelector('.brain-host [role=application]')",
    "ms": 20000,
}


SPOTS = [
    (0.05, -0.10),
    (0.30, -0.28),
    (0.34, 0.06),
    (-0.20, 0.20),
    (0.0, 0.34),
    (0.44, -0.48),
]  # made_up's cluster middles


def named(home: dict, long: bool = False) -> dict:
    """The fixture's home with a middle (`centre`) on every region, as a real brain has: the made-up one has none, so no region name shows.
    With `long`, the regions carry long names, as a real vault's do."""
    d = json.loads(json.dumps(home))
    words = [
        "Distributed systems and consensus protocols",
        "Placements",
        "Operating systems internals",
        "DBMS",
        "Reading list",
        "Health",
    ]
    for k, lobe in enumerate(d["brain"]["lobes"]):
        lobe["centre"] = [SPOTS[k][0], 0.0, SPOTS[k][1]]
        if long:
            lobe["title"] = words[k]
    return d


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_shots_of_the_dark_galaxy_and_the_dark_brain(tmp_path, big):
    out = run(
        tmp_path,
        snap(tmp_path, named(big, long=True)),
        [
            BRAIN_UP,
            {"op": "wait", "ms": 1500},
            *_shot("brx-3d-dark-desktop.png"),
            {"op": "click", "sel": ".bk-seg [data-id=galaxy]"},
            {"op": "wait", "ms": 2500},
            *_shot("brx-galaxy-dark-desktop.png"),
        ],
        scheme="dark",
    )
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_shots_of_the_brain_in_forced_colours(tmp_path, big):
    out = run(
        tmp_path,
        snap(tmp_path, named(big, long=True)),
        [
            BRAIN_UP,
            {"op": "media", "features": [{"name": "forced-colors", "value": "active"}]},
            {"op": "wait", "ms": 1500},
            *_shot("brx-3d-forced-desktop.png"),
        ],
    )
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_list_keeps_the_night_in_light_and_in_dark_and_the_clusters_tab_has_its_own_columns(
    tmp_path, big
):
    probe = """(() => { const st = getComputedStyle(document.querySelector('#brain-stage')), tb = document.querySelector('.bk-table'), rgb = (s) => (s.match(/[\\d.]+/g) || []).map(Number);
      const lum = (c) => { const [r, g, b] = rgb(c).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
      return { view: document.querySelector('#brain-stage').dataset.view, bg: st.backgroundImage, tx: st.getPropertyValue('--tx').trim(), table: lum(getComputedStyle(tb).backgroundColor),
        heads: [...document.querySelectorAll('.bk-table thead th')].map((e) => e.textContent), sorts: [...document.querySelectorAll('.bk-table thead th')].map((e) => e.getAttribute('aria-sort')),
        chev: document.querySelectorAll('.bk-table thead th .bk-sort svg').length, ph: document.querySelector('#bk-filter').placeholder,
        dock: getComputedStyle(document.querySelector('.ks-dock') || document.body).getPropertyValue('--tx').trim() }; })()"""
    steps = [
        BRAIN_UP,
        {"op": "click", "sel": ".bk-seg [data-id=list]"},
        {"op": "until", "js": "!!document.querySelector('.bk-table tbody tr')", "ms": 5000},
        {"op": "wait", "ms": 400},
        {"op": "eval", "as": "all", "js": probe},
        {"op": "click", "sel": ".bk-presets button:nth-child(2)"},
        {"op": "wait", "ms": 200},
        {"op": "eval", "as": "clusters", "js": probe},
        {
            "op": "eval",
            "as": "cells",
            "js": "[...document.querySelectorAll('.bk-table tbody tr:nth-child(1) td')].map((e) => [e.textContent, getComputedStyle(e).whiteSpace])",
        },
        {"op": "click", "sel": ".bk-presets button:nth-child(1)"},
        {"op": "wait", "ms": 200},
    ]
    light = run(tmp_path, snap(tmp_path, big), [*steps, *_shot("brx-list-light-desktop.png")])
    dark = run(tmp_path, snap(tmp_path, big), steps, scheme="dark")
    a, c = light["by"]["all"], light["by"]["clusters"]
    assert a["view"] == "list" and a["bg"] == "none"  # the stage's night is not under the List
    assert a["table"] < 0.1  # the night's charcoal table: no flip to the day sky (B2)
    assert dark["by"]["all"]["table"] < 0.1  # in the user's dark theme the List is dark too
    assert (
        a["heads"] == ["Name", "Cluster", "Kind", "Kept", "Next review"]
        and a["ph"] == "Filter memories…"
    )
    assert c["heads"] == ["Name", "Memories", "Due", "Last kept"]  # no empty Cluster or Next review
    assert (
        c["sorts"][3] == "descending" and a["sorts"][3] == "descending"
    )  # newest kept first, said by aria-sort
    assert c["chev"] == 4 and a["chev"] == 3
    assert all(ws == "nowrap" for _, ws in light["by"]["cells"][1:])  # a count stays on one line
    assert light["errors"] == [] and dark["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_names_end_at_a_word_the_due_chip_says_its_scope_the_filter_frames_its_matches_and_the_key_folds_out_the_top_clusters(
    tmp_path, big
):
    brain = "document.querySelector('.brain-host').kfBrain"
    shown = "[...document.querySelectorAll('.brain-host svg text')].filter((e) => e.parentNode.style.display !== 'none').map((e) => e.textContent)"
    out = run(
        tmp_path,
        snap(tmp_path, named(big, long=True)),
        [
            BRAIN_UP,
            {"op": "wait", "ms": 1200},
            {"op": "eval", "as": "brain_names", "js": shown},
            {"op": "click", "sel": ".bk-seg [data-id=galaxy]"},
            {"op": "wait", "ms": 2000},
            {"op": "eval", "as": "galaxy_names", "js": shown},
            {"op": "click", "sel": ".bk-seg [data-id=brain]"},
            {"op": "wait", "ms": 1500},
            {
                "op": "eval",
                "as": "due",
                "js": "[document.querySelector('.bk-due').textContent, !!document.querySelector('.bk-row .k-chip-icon')]",
            },
            # the scope is a Tip now (not a native title): it opens on hover after its delay
            {"op": "move", "sel": ".bk-due"},
            {"op": "until", "js": "!!document.querySelector('.tip')", "ms": 3000},
            {"op": "eval", "as": "due_tip", "js": "document.querySelector('.tip').textContent"},
            {"op": "moveaway"},
            # the filter: the matches are counted inside the pill, the rest dims and the camera flies to the matches
            {"op": "eval", "as": "cam0", "js": f"JSON.stringify({brain}.camera)"},
            {"op": "eval", "js": A("setv('#bk-filter', 'Memory 1064'); return 1;")},
            {"op": "wait", "ms": 1500},
            {
                "op": "eval",
                "as": "found",
                "js": f"[document.querySelector('.bk-filter .bk-matches')?.textContent, JSON.stringify({brain}.camera)]",
            },
            {"op": "eval", "js": A("setv('#bk-filter', ''); return 1;")},
            {"op": "wait", "ms": 1500},
            {
                "op": "eval",
                "as": "cleared",
                "js": f"[!!document.querySelector('.bk-matches'), JSON.stringify({brain}.camera)]",
            },
            # the key: the first visit shows the cluster colours opened (the dots on the stage have names beside them), the fold closes them, a name picks its cluster
            {
                "op": "eval",
                "as": "fold0",
                "js": "[document.querySelector('.bk-fold').getAttribute('aria-expanded'), [...document.querySelectorAll('.bk-top-clusters .bk-link')].map((e) => e.textContent)]",
            },
            {"op": "click", "sel": ".bk-fold"},
            {"op": "wait", "ms": 200},
            {
                "op": "eval",
                "as": "fold1",
                "js": "[document.querySelector('.bk-fold').getAttribute('aria-expanded'), document.querySelectorAll('.bk-top-clusters li').length]",
            },
            {"op": "click", "sel": ".bk-fold"},
            {"op": "wait", "ms": 200},
            {"op": "click", "sel": ".bk-top-clusters li:nth-child(1) .bk-link"},
            {"op": "until", "js": "!!document.querySelector('#bk-drawer')", "ms": 5000},
            {
                "op": "eval",
                "as": "card",
                "js": "document.querySelector('#bk-drawer h2').textContent",
            },
        ],
        scheme="dark",
    )
    v = out["by"]
    longest = "Distributed systems and consensus protocols"

    def at_a_word(text: str) -> bool:
        """Every name with an ellipsis stops where the full name has a space."""
        stem = text.split("…")[0].rstrip()
        return "…" not in text or (longest.startswith(stem) and longest[len(stem)] == " ")

    names = v["brain_names"] + v["galaxy_names"]
    assert any("Distributed" in n for n in names)  # the long name shows, and
    assert all(at_a_word(n.split(" · ")[0].split(", ")[0]) for n in names), (
        names
    )  # is never cut mid-word
    assert (
        len([n for n in v["galaxy_names"] if " · " in n]) <= 8
    )  # at most the eight largest at the overview
    assert v["due"][0] == "21 due now" and "today or earlier" in v["due_tip"]
    assert v["found"][0] == "1 match" and v["found"][1] != v["cam0"]  # the camera flew to the match
    assert (
        v["cleared"][0] is False and v["cleared"][1] != v["found"][1]
    )  # and back to the whole brain
    assert v["fold0"][0] == "true" and len(v["fold0"][1]) == 6  # opened on the first visit
    assert v["fold1"] == ["false", 0]
    assert v["card"] == longest  # the biggest cluster first (made_up's first, renamed here)
    assert out["errors"] == [] and out["csp"] == []


# B5/B7: the stage's labels never overlap each other (topic names, group names and the hub callouts), over a few seconds of the idle spin
PLATES = """(() => { const out = []; for (const g of document.querySelectorAll('.brain-host svg g')) { const r = g.querySelector(':scope > rect'); if (!r || !g.querySelector(':scope > text')) continue; let el = g, hid = false; while (el && el.tagName !== 'svg') { const cs = getComputedStyle(el); if (cs.display === 'none' || +cs.opacity === 0) { hid = true; break; } el = el.parentElement; } if (hid) continue; const b = r.getBoundingClientRect(); out.push([[...g.querySelectorAll(':scope > text')].map((t) => t.textContent).join(' / '), b.left, b.top, b.right, b.bottom]); } const hits = []; for (let i = 0; i < out.length; i++) for (let j = i + 1; j < out.length; j++) { const a = out[i], b = out[j]; if (a[1] < b[3] && a[3] > b[1] && a[2] < b[4] && a[4] > b[2]) hits.push([a[0], b[0]]); } return {n: out.length, hits}; })()"""
READY_PLATES = PLATES.replace("return {n: out.length, hits}; })()", "return out.length >= 3; })()")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_3d_labels_never_overlap_one_another_while_the_brain_idles(tmp_path, big):
    sample = [
        {"op": "eval", "as": f"s{i}", "js": PLATES} if j == 0 else {"op": "wait", "ms": 700}
        for i in range(5)
        for j in range(2)
    ]
    out = run(
        tmp_path,
        snap(tmp_path, named(big)),
        [
            {
                "op": "until",
                "js": "!!document.querySelector('.brain-host [role=application]')",
                "ms": 20000,
            },
            {"op": "click", "sel": ".bk-key-head"},
            {
                "op": "until",
                "js": READY_PLATES,
                "ms": 20000,
            },  # the names are placed: a slow runner takes longer than a fixed wait
            {"op": "wait", "ms": 3000},
            *sample,
        ],
        # the watchdog spans the whole run, and each `until` gets 3x its time on CI (60 s each): a
        # run that spent ~117 s in them tripped the default 120 s at the 3 s wait
        limit=240,
    )
    seen = [out["by"][f"s{i}"] for i in range(5)]
    assert max(s["n"] for s in seen) >= 3, seen  # labels did show
    assert [s["hits"] for s in seen] == [[]] * 5, seen


# the label rules of the brain page (brain3d.js: LABELS, setSafe; Stage3D.tsx tells it the margins): at the default zoom every topic name is a pill, none touches another
# (8 px), none sits in the strip above the ask bar, the hub callouts and group names (tier 2) are hidden, and the brain and the galaxy fit inside the safe rectangle
LABEL_RULES = """(() => { const st = document.querySelector('.bk-stage3d').getBoundingClientRect(), b = document.querySelector('.brain-host').kfBrain;
  const L = [...document.querySelectorAll('.brain-host svg g[data-label]')].filter((g) => g.style.display !== 'none' && +(g.querySelector(':scope > text')?.getAttribute('opacity') ?? 1) > 0.05).map((g) => {
    const r = g.querySelector(':scope > rect').getBoundingClientRect(); return [g.getAttribute('data-label'), r.left - st.left, r.top - st.top, r.right - st.left, r.bottom - st.top]; });
  return { W: st.width, H: st.height, L, safe: b.safe, ext: b.extent, view: b.view() }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_default_zoom_keeps_every_label_clear_of_the_others_and_the_ask_bar_and_inside_the_safe_frame(
    tmp_path, big
):
    steps = [
        BRAIN_UP,
        {
            "op": "click",
            "sel": ".bk-key-head",
        },  # the first visit's open key is folded: the brain has the room
        {"op": "wait", "ms": 1500},
        {"op": "eval", "as": "brain", "js": LABEL_RULES},
        {"op": "click", "sel": ".bk-seg [data-id=galaxy]"},
        {"op": "wait", "ms": 2500},
        {"op": "eval", "as": "galaxy", "js": LABEL_RULES},
    ]
    out = run(
        tmp_path, snap(tmp_path, named(big)), steps, width=1280, height=800
    )  # named(): the made-up brain has no topic centres, so no names
    for name in ("brain", "galaxy"):
        v = out["by"][name]
        assert v["view"] == name
        # the open rails (336 px from the stage's edge, at 1280) and 16 px of air on the left; the dock's 88 px on the right
        assert v["safe"] == {"top": 112, "right": 88, "bottom": 92, "left": 352}, v["safe"]
        labels = v["L"]
        assert [k for k, *_ in labels if k == "tier1"], labels  # the topic names show, as pills
        assert not [k for k, *_ in labels if k == "tier2"], (
            labels
        )  # callouts and group names wait for a zoom
        for k, *_, y1 in labels:
            assert y1 <= v["H"] - 92 + 0.5, (k, y1)  # nothing in the strip above the ask bar
        for i, a in enumerate(labels):
            for b in labels[i + 1 :]:
                gap = max(a[1] - b[3], b[1] - a[3], a[2] - b[4], b[2] - a[4])
                assert gap >= 8 - 0.5, (a, b, gap)
        x0, y0, x1, y1 = v[
            "ext"
        ]  # the whole picture: the brain with its stem, or the galaxy's outer ring
        assert y0 >= 112 - 6 and y1 <= v["H"] - 92 + 6 and x1 <= v["W"] - 88 + 6, v["ext"]
    assert out["errors"] == []


# ---- the Look menu on the page (LookMenu.tsx): live, kept in the Settings key, reset; the galaxy's calm extras follow the quality tier ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_look_menu_applies_live_is_kept_and_reset_and_the_galaxy_stars_follow_the_quality(
    tmp_path, big
):
    brain = "document.querySelector('.brain-host').kfBrain"
    probe = f"""(() => {{ const b = {brain}, s = b.style, g = b.galaxyLook;
      return {{ ls: localStorage.getItem('keepfold.brain.style'), glow: s.nodeGlow, size: s.nodeScale, spread: s.spread, spin: b.spin, stars: g ? g.drawn.stars : -1 }}; }})()"""

    def row(name: str, value: str) -> dict:
        return {"op": "click", "sel": f".bk-look-pop [data-row={name}] [data-id={value}]"}

    esc = {"op": "key", "key": "Escape", "code": "Escape", "vk": 27}
    # what a step waits for is named, not timed: a slow runner paints the software-GL brain late (the whole run has the 240 s watchdog, each `until` 3x its time on CI)
    stars = f"(() => {{ const g = {brain}.galaxyLook; return g ? g.drawn.stars : -1; }})()"
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            {
                "op": "until",
                "js": "!!document.querySelector('.brain-host [role=application]')",
                "ms": 20000,
            },
            {"op": "wait", "ms": 500},
            {"op": "click", "sel": ".bk-look-btn"},
            {"op": "wait", "ms": 400},
            row("glow", "more"),
            row("size", "less"),
            row("spread", "more"),
            {"op": "click", "sel": ".bk-look-pop [data-row=spin] [role=switch]"},
            {
                "op": "until",
                "js": f"(() => {{ const b = {brain}, s = b.style; return s.nodeGlow > 0.3 && s.nodeScale < 1 && s.spread > 1 && b.spin === false; }})()",
                "ms": 10000,
            },
            {"op": "eval", "as": "set", "js": probe},
            {"op": "click", "sel": ".bk-look-head .k-btn"},
            {
                "op": "until",
                "js": f"(() => {{ const b = {brain}, s = b.style; return s.nodeGlow === 0.3 && s.nodeScale === 1 && s.spread === 1 && b.spin === true; }})()",
                "ms": 10000,
            },
            {"op": "eval", "as": "reset", "js": probe},
            esc,
            {"op": "wait", "ms": 300},
            {"op": "click", "sel": ".bk-seg [data-id=galaxy]"},
            {"op": "until", "js": f"{stars} > 0", "ms": 10000},
            {"op": "eval", "as": "balanced", "js": probe},
            {"op": "click", "sel": ".bk-look-btn"},
            {"op": "wait", "ms": 400},
            {
                "op": "eval",
                "as": "no_spread",
                "js": "!document.querySelector('.bk-look-pop [data-row=spread]')",
            },
            row("quality", "low"),
            {"op": "until", "js": f"{stars} === 0", "ms": 10000},
            {"op": "eval", "as": "low", "js": probe},
            esc,
        ],
        limit=240,  # the watchdog spans the whole run: a slow runner once spent 120 s before the reset click
    )
    v = out["by"]
    ls = json.loads(v["set"]["ls"])
    assert ls == {"glow": "more", "size": "less", "spread": "more", "spin": False}
    s = v["set"]
    assert s["glow"] > 0.3 and s["size"] < 1 and s["spread"] > 1 and s["spin"] is False
    r = v["reset"]
    assert r["ls"] is None and (r["glow"], r["size"], r["spread"], r["spin"]) == (0.3, 1, 1, True)
    assert v["balanced"]["stars"] > 0 and v["low"]["stars"] == 0  # Low drops the faint stars
    assert v["no_spread"] is True  # spreading the topics is the brain's, not the galaxy's
    assert out["errors"] == [] and out["csp"] == []


# ---- a picked topic dims the others: the name fades, the dot keeps the topic's colour at full opacity (brain3d.js setPill) ----
DOTS = """(() => { const eff = (el) => { let o = 1; for (let e = el; e && e.tagName !== 'svg'; e = e.parentElement) o *= (+(e.getAttribute('opacity') ?? 1)) * (e.style?.opacity ? +e.style.opacity : 1); return o; };
  return [...document.querySelectorAll('.brain-host svg g[data-label=tier1]')].filter((g) => g.style.display !== 'none').map((g) => ({
    name: g.querySelector('text tspan')?.textContent ?? '', dot: g.querySelector(':scope > circle')?.getAttribute('fill') ?? null,
    dotOpacity: eff(g.querySelector(':scope > circle')), text: eff(g.querySelector(':scope > text')) })); })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_dimmed_topic_pill_keeps_its_dot_at_the_cluster_colour_at_full_opacity(tmp_path, big):
    out = run(
        tmp_path,
        snap(tmp_path, named(big)),
        [
            BRAIN_UP,
            {"op": "wait", "ms": 1500},
            {"op": "eval", "as": "rest", "js": DOTS},
            {"op": "click", "sel": '.brain-host svg g[data-label=tier1]:not([style*="none"])'},
            {"op": "wait", "ms": 900},
            {"op": "eval", "as": "picked", "js": DOTS},
            # the galaxy morph dims the others too (the sun's names): there the dot fades with its name instead
            {"op": "click", "sel": ".bk-seg [data-id=galaxy]"},
            {"op": "wait", "ms": 1500},
            {"op": "eval", "as": "morphed", "js": DOTS},
        ],
    )
    rest = {p["name"]: p for p in out["by"]["rest"]}
    picked = out["by"]["picked"]
    dimmed = [p for p in picked if p["text"] < 0.99]
    assert dimmed, picked  # picking a topic dimmed the others, so the test looks at a dimmed pill
    for p in dimmed:
        # the dot is drawn at full opacity though its pill is dimmed, and a topic that was also at rest keeps the same colour
        assert p["dotOpacity"] == 1, p
        if p["name"] in rest:
            assert p["dot"] == rest[p["name"]]["dot"], p
    morphed = [p for p in out["by"]["morphed"] if p["text"] < 0.99]
    assert morphed, out["by"]["morphed"]  # the galaxy keeps the pick, so its morph dims the others
    for p in morphed:
        assert abs(p["dotOpacity"] - p["text"]) < 0.02, p  # the morph's dimming reaches the dot too
    assert out["errors"] == []
