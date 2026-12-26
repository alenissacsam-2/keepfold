# ruff: noqa: E501, F811
"""The Brain's rails and stage options (web/src/dash/brain/Rails.tsx, Slice.tsx, Stage3D.tsx, the engine's slab): the five rails list what to look at as text (a hostile
title is never an element), a row picks its page, "Link it" writes after exactly one click and only in the live app, a topic hidden for a shared screen is off the stage and out of every
rail, the slicing slab keeps one band bright, an AI app's read rings the pages it was given (and under reduced motion nothing turns), and the stage's names keep off the rails
and off each other on the 6,000-page fixture at 1280 and 1024 wide. Skipped without node 22+ or a Chromium browser."""

import os
from pathlib import Path

import pytest
from _web_dash_helpers import E, run, url  # noqa: F401  (a fixture)
from test_web_dash_brain import HOSTILE, app, big, demo, go, made_up, snap  # noqa: F401  (fixtures)
from test_web_skeleton import live  # noqa: F401  (a fixture)

SHOTS = os.environ.get("KEEPFOLD_SHOTS")  # a folder: the overlap test then saves its pictures
READY = [
    {
        "op": "until",
        "js": "!!document.querySelector('.brain-host [role=application]')",
        "ms": 30000,
    },
    {"op": "wait", "ms": 900},
]
BRAIN = "document.querySelector('.brain-host').kfBrain"
OPEN_MENU = {
    "op": "click",
    "sel": ".bk-look-btn",
}  # the slice and the hidden topics are the Look menu's last section
FOLD_OPEN = {
    "op": "click",
    "sel": ".bk-hide-det > summary",
}  # the topics list is folded until it is asked for or a topic is hidden


def _shot(name: str) -> list:
    return [{"op": "shot", "path": str(Path(SHOTS) / name)}] if SHOTS else []


def railed(home: dict) -> dict:
    """`home` with rails over its made-up pages: the first page is an orphan (hostile title when `home` is) with a suggested link, and so on."""
    ids = [p["id"] for p in home["pages"]]
    home["rails"] = {
        "week": [{"c": "c0", "n": 4}, {"c": "c1", "n": 2}],
        "orphans": {"n": 9, "rows": [{"id": ids[0], "to": ids[3]}, {"id": ids[1]}]},
        "gaps": {"n": 1, "rows": [{"a": "c1", "b": "c2", "tag": "limits"}]},
        "due": {"n": 1, "rows": [{"id": ids[5]}]},
        "stubs": {"n": 1, "rows": [{"id": "missing-page", "n": 2, "by": [ids[2], ids[4]]}]},
    }
    return home


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_rails_list_what_to_look_at_as_text_and_a_row_picks_its_page(tmp_path, demo):
    home = railed(made_up(demo, 300, hostile=True))
    out = run(
        tmp_path,
        snap(tmp_path, home),
        [
            *READY,
            E(
                "tabs",
                "[...document.querySelectorAll('.bk-rails-tabs .k-chip')].map((e) => e.textContent + ':' + e.getAttribute('aria-pressed'))",
            ),
            E(
                "week",
                "[...document.querySelectorAll('.bk-rail-list li')].map((e) => e.textContent)",
            ),
            {"op": "click", "sel": ".bk-rails-tabs .k-chip:nth-child(2)"},
            {"op": "wait", "ms": 200},
            E(
                "orphans",
                "[...document.querySelectorAll('.bk-rail-list li')].map((e) => e.textContent)",
            ),
            *_shot("rails-orphans.png"),
            E(
                "inert",
                "document.querySelectorAll('.bk-rails a, .bk-rails img, .bk-rails script, .bk-rails svg image').length",
            ),
            E("live_only", "document.querySelectorAll('.bk-rails .k-btn').length"),
            {"op": "click", "sel": ".bk-rails-tabs .k-chip:nth-child(5)"},
            {"op": "wait", "ms": 200},
            E(
                "wanted",
                "[...document.querySelectorAll('.bk-rail-list li')].map((e) => e.textContent)",
            ),
            {"op": "click", "sel": ".bk-rail-name"},
            {"op": "until", "js": "!!document.querySelector('#bk-drawer')"},
            E(
                "picked",
                "document.querySelector('#bk-drawer h2, #bk-drawer h3, #bk-drawer .t-title')?.textContent ?? document.querySelector('#bk-drawer').textContent.slice(0, 40)",
            ),
            {"op": "click", "sel": ".bk-rails-toggle"},
            {"op": "wait", "ms": 200},
            E("folded", "document.querySelector('#bk-rails-body').hidden"),
        ],
    )
    v = out["by"]
    assert [x.split(":")[0] for x in v["tabs"]] == [
        "This week",
        "Orphans9",
        "Gaps1",
        "Due1",
        "Wanted1",
    ]
    assert v["tabs"][0].endswith(":true")  # the first with something in it opens
    assert v["week"][0] == HOSTILE + "4 pages changed"  # a hostile topic name is text
    assert any(x.startswith(HOSTILE) for x in v["orphans"])  # so is a hostile page title
    assert v["inert"] == 0  # no link, image or script came out of a note's text
    assert v["live_only"] == 0  # a snapshot cannot write: no "Link it", no question for the ask bar
    assert v["wanted"] == ["?missing pagelinked from 2 notes"]
    assert v["picked"] and v["folded"] is True
    assert out["errors"] == [] and out["csp"] == []


LINK_STUBS = """
window.__stub['/api/xray'] = { clients: [] };
window.__stub['/api/brain/link'] = (u, o) => { (window.__linked = window.__linked || []).push(JSON.parse(o.body)); return { ok: true, said: 'Linked' }; };
"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_link_it_writes_after_one_click_and_never_on_its_own(tmp_path, url, big):
    home = railed(big)
    out = run(
        tmp_path,
        go(url),
        [
            *READY,
            {"op": "click", "sel": ".bk-rails-tabs .k-chip:nth-child(2)"},
            {"op": "wait", "ms": 300},
            E(
                "before",
                "[window.__calls.filter((c) => c.startsWith('POST')), [...document.querySelectorAll('.bk-rail-list .k-btn')].map((b) => b.textContent)]",
            ),
            {"op": "click", "sel": ".bk-rail-list .k-btn"},
            {"op": "wait", "ms": 600},
            E(
                "after",
                "[window.__linked, [...document.querySelectorAll('.bk-rail-list .k-btn')].map((b) => b.textContent + ':' + b.getAttribute('aria-disabled'))]",
            ),
            {"op": "click", "sel": ".bk-rail-list .k-btn"},
            {"op": "wait", "ms": 300},
            E("again", "window.__linked.length"),
            {"op": "click", "sel": ".bk-rails-tabs .k-chip:nth-child(3)"},
            {"op": "wait", "ms": 200},
            E(
                "gap",
                "[[...document.querySelectorAll('.bk-rail-list .k-btn')].map((b) => b.textContent), window.__calls.filter((c) => c.startsWith('POST')).length]",
            ),
            {"op": "click", "sel": ".bk-rail-list .k-btn"},
            E("filled", "document.querySelector('.ks-dock-input').value"),
        ],
        init=app(home, LINK_STUBS),
    )
    v = out["by"]
    ids = [p["id"] for p in big["pages"]]
    assert v["before"] == [[], ["Link it"]]  # offered, not done
    assert v["after"][0] == [{"from": ids[0], "to": ids[3]}] and v["after"][1] == ["Linked:true"]
    assert v["again"] == 1  # a second click writes nothing
    assert v["gap"] == [["What connects these?"], 1]  # the question is not a write
    assert (
        v["filled"] == "What connects Placements and Operating systems?"
    )  # it fills the ask bar and sends nothing
    assert out["errors"] == []


XRAY = "window.__stub['/api/xray'] = {{ clients: [{{ client: 'claude-code', calls: [{{ ts: '{ts}', served: [{{ items: [{items}] }}] }}] }}] }};"


def asked(ts: str, *ids: str) -> str:
    return XRAY.format(ts=ts, items=", ".join(f"{{ id: '{i}', title: '{i}' }}" for i in ids))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_pages_an_ai_app_was_given_pulse_and_under_reduced_motion_nothing_turns(tmp_path, url, big):
    ids = [p["id"] for p in big["pages"]]
    out = run(
        tmp_path,
        go(url),
        [
            *READY,
            E(
                "start", f"[{BRAIN}.reading, {BRAIN}.camera.yaw]"
            ),  # what was asked before the page opened rings nothing
            E(
                "later",
                f"(() => {{ {asked('2099-01-01T00:00:01Z', ids[7], ids[8], 'gone-page')} document.dispatchEvent(new Event('visibilitychange')); return 1; }})()",
            ),
            {"op": "wait", "ms": 600},
            E("rung", f"{BRAIN}.reading"),
            {"op": "wait", "ms": 5200},  # past the idle turn's 4 s
            E("end", f"{BRAIN}.camera.yaw"),
        ],
        init=app(big, asked("2098-12-31T00:00:00Z", ids[6])),
        reduced=True,
    )
    v = out["by"]
    assert v["start"][0] == []
    assert v["rung"] == [ids[7], ids[8]]  # the unknown page is skipped, the read once each
    assert v["end"] == v["start"][1]  # reduced motion: the brain never turned
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hidden_topics_leave_the_stage_and_every_rail_and_the_slab_keeps_one_band(tmp_path, demo):
    home = railed(made_up(demo, 300))
    first = {c: next(p["id"] for p in home["pages"] if p["cluster"] == c) for c in ("c0", "c1")}
    out = run(
        tmp_path,
        snap(tmp_path, home),
        [
            *READY,
            E("shown", f"[{BRAIN}.shows({first['c0']!r}), {BRAIN}.shows({first['c1']!r})]"),
            OPEN_MENU,
            {"op": "wait", "ms": 400},
            FOLD_OPEN,
            E(
                "topics",
                "[...document.querySelectorAll('.bk-hide label')].map((e) => e.textContent)",
            ),
            {"op": "click", "sel": ".bk-hide li:first-child input"},
            {"op": "wait", "ms": 300},
            E(
                "hidden",
                f"[{BRAIN}.shows({first['c0']!r}), {BRAIN}.shows({first['c1']!r}), document.querySelector('.bk-look-btn[data-on]') !== null, [...document.querySelectorAll('.bk-top-clusters button')].length]",
            ),
            {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
            {"op": "wait", "ms": 300},
            E(
                "rails",
                "[...document.querySelectorAll('.bk-rail-list li')].map((e) => e.textContent)",
            ),
            OPEN_MENU,
            {"op": "wait", "ms": 400},
            {"op": "click", "sel": ".bk-hide li:first-child input"},
            {"op": "click", "sel": ".bk-look-pop [data-id=front]"},
            {"op": "wait", "ms": 400},
            E("slab", f"[{BRAIN}.slab, !!document.querySelector('.bk-slab')]"),
            E(
                "move",
                "(() => { const e = document.querySelector('.bk-slab'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, '80'); e.dispatchEvent(new Event('input', { bubbles: true })); return 1; })()",
            ),
            {"op": "wait", "ms": 300},
            E("moved", f"{BRAIN}.slab"),
            {"op": "click", "sel": ".bk-look-pop [data-id=off]"},
            {"op": "wait", "ms": 300},
            E("off", f"[{BRAIN}.slab, !!document.querySelector('.bk-slab')]"),
        ],
    )
    v = out["by"]
    assert v["shown"] == [True, True]
    assert len(v["topics"]) == 6 and v["topics"][0] == "Data structures"
    assert v["hidden"][:3] == [
        False,
        True,
        True,
    ]  # topic one is off the stage; the other stays; the menu button says so
    assert all("Data structures" not in x for x in v["rails"])  # This week's row for it is gone too
    assert v["slab"] == [{"axis": 2, "pos": 0.5}, True]
    assert v["moved"] == {"axis": 2, "pos": 0.8}
    assert v["off"] == [None, False]
    assert out["errors"] == []


def _gaps(width: int, shot: str) -> list:
    return [
        {"op": "viewport", "w": width, "h": 800 if width > 1100 else 768},
        {"op": "wait", "ms": 1200},
        E(
            "plates",
            """(() => {
              const box = (e) => e.getBoundingClientRect(), live = (e) => box(e).width > 0 && box(e).height > 0;
              const plates = [...new Set([...document.querySelectorAll('.brain-host svg g > text')].map((t) => t.parentNode))].filter(live).map(box);
              const rails = box(document.querySelector('.bk-rails')), hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
              let pairs = 0;
              for (let i = 0; i < plates.length; i++) for (let j = i + 1; j < plates.length; j++) if (hit(plates[i], plates[j])) pairs++;
              return [plates.length, pairs, plates.filter((p) => hit(p, rails)).length];
            })()""",
        ),
        *([{"op": "shot", "path": str(Path(SHOTS) / shot)}] if SHOTS else []),
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("width", [1280, 1024])
def test_the_stage_names_keep_off_each_other_and_off_the_rails_on_6000_pages(tmp_path, demo, width):
    home = railed(made_up(demo, 6000))
    out = run(
        tmp_path,
        snap(tmp_path, home),
        [*READY, *_gaps(width, f"rails-{width}.png")],
        width=width,
        height=800,
    )
    count, pairs, under_rails = out["by"]["plates"]
    assert pairs < 100 and under_rails == 0, (width, count, pairs, under_rails)
    assert out["errors"] == []
