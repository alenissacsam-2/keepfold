# ruff: noqa: E501, F811
"""The Library and reader in the real browser: hostile text, snapshot, a11y, shots and layout.
Part 3 of 3; the shared setup is in _web_dash_library_helpers.py."""

import json
import os
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    OPEN_PAL,
    PAGES,
    STUB,
    E,
    U,
    clean,
    run,
    serve,
    type_text,
    url,
)
from _web_dash_library_helpers import (
    CHATS,
    COUNT,
    ESC,
    EVIL,
    FROM,
    HOSTILE,
    LIBTAB,
    RDR,
    READER,
    READY,
    RELOCK,
    RH2,
    SRC,
    TITLES,
    A,
    P,
    app,
    lib_home,
    page,
    snap,
    tab,
)
from _web_shell_helpers import click, key, until, wait
from a11y_harness import check_a11y
from test_app import (  # noqa: F401  (a fixture)
    call,
    fakes,
)
from test_web_dash_brain import APP as BRAIN_APP
from test_web_dash_brain import (  # noqa: F401  (a fixture)
    BRAIN,
    TIME,
    demo,
)
from test_web_dash_home import APP as HOME_APP
from test_web_dash_home import rich as rich_home
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/d3lib-shots"))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hostile_titles_summaries_properties_tags_and_body_stay_text_with_no_element_and_no_href(
    tmp_path, url
):
    bad = "img, iframe, object, embed, script, svg[onload], [onerror], [onclick], a[href^=javascript], a[href^=data]"
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            E("pwn0", "typeof window.__pwn"),
            E(
                "title_cell",
                "document.querySelector('#ltable tbody tr:nth-child(1) .lib-ttl').innerText",
            ),
            E(
                "table_bad",
                f"document.querySelectorAll('#ltable {bad.replace(', ', ', #ltable ')}').length",
            ),
            click("#ltable tbody tr:nth-child(1) .linkbtn"),
            U("open", RDR),
            E("h2", RH2 + ".textContent"),
            E("sum", "document.querySelector('.rd-sum').textContent"),
            E("prop", "document.querySelector('.rd-props td').textContent"),
            E("tag", "document.querySelector('#rd-tags button').textContent"),
            E("body", "document.querySelector('#rd-md').textContent.replace(/\\s+/g, ' ').trim()"),
            E(
                "reader_bad",
                f"document.querySelectorAll('#reader {bad.replace(', ', ', #reader ')}').length",
            ),
            E(
                "hrefs",
                "[...document.querySelectorAll('#reader a, #ltable a')].map((a) => a.getAttribute('href'))",
            ),
            E("wl", "document.querySelectorAll('#rd-md .wl').length"),
            E("quote", "document.querySelector('#rd-md blockquote').textContent"),
            E("cell", "document.querySelector('#rd-md td').textContent"),
            E(
                "self_link_chip",
                "[...document.querySelectorAll('#reader h3')].filter((h) => h.textContent === 'Links').length",
            ),
            E("pwn", "typeof window.__pwn"),
            E(
                "all_bad",
                f"document.querySelectorAll('main {bad.replace(', ', ', main ')}').length",
            ),
        ],
        init=app(lib_home([EVIL, *P])),
    )
    v = out["by"]
    assert (
        v["pwn0"] == "undefined"
        and v["pwn"] == "undefined"
        and v["title_cell"].startswith(HOSTILE)
        and v["table_bad"] == 0
    )
    assert v["h2"] == HOSTILE and v["sum"] == HOSTILE and v["prop"] == HOSTILE
    assert v["tag"] == "#" + HOSTILE
    assert v["body"].startswith(
        f"before after a end {HOSTILE} <b>bold</b> <script>window.__pwn=3</script>"
    ), v["body"]  # the image is gone, the link keeps its label
    assert (
        "x](y)" not in v["body"]
        and "evil.example" not in v["body"]
        and "data:image" not in v["body"]
        and "b and done" in v["body"]
    )
    assert v["reader_bad"] == 0 and v["all_bad"] == 0 and v["wl"] == 0
    assert v["hrefs"] == ["obsidian://open?vault=My%20Vault&file=evil%2Fnote.md"], v["hrefs"]
    assert v["quote"] == HOSTILE and v["cell"] == HOSTILE
    clean(out)


# ---- 14. the snapshot: the Library and the reader work from the blob alone, under the hash CSP ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_library_and_reader_make_no_request_and_keep_obsidian_and_drop_from_this_chat(
    tmp_path,
):
    f = snap(tmp_path, lib_home(CHATS))
    out = run(
        tmp_path,
        f,
        [
            READY,
            tab("library"),
            until("!!document.querySelector('#ltable')"),
            E("n", COUNT),
            E(
                "typed",
                A(
                    "setv('#lq', 'series'); await sleep(350); const r = "
                    + TITLES
                    + "; setv('#lq', ''); await sleep(350); return r; "
                ),
            ),
            click("#lpresets [data-k=chat]"),
            E("chats", TITLES),
            click("#ltable tbody tr:nth-child(1) .linkbtn"),
            U("open", RDR),
            wait(800),
            E(
                "rd",
                "["
                + RH2
                + ".textContent, !!document.querySelector('#rd-from'), !!document.querySelector('#rd-obsidian'), document.querySelector('#rd-obsidian').getAttribute('href')]",
            ),
            click("#reader .dbtn"),
            click("#lpresets [data-k=all]"),
            E("clear", A("setv('#lq', ''); await sleep(350); return 1; ")),
            click("#ltable tbody tr:nth-child(3) .linkbtn"),
            U("open2", RDR),
            click("#rd-tags button"),
            E("tag", COUNT),
            E("calls", "window.__calls"),
            E(
                "resources",
                "performance.getEntriesByType('resource').map((r) => r.name).filter((n) => !n.startsWith('data:'))",
            ),
            E(
                "meta",
                "document.querySelector('meta[http-equiv=Content-Security-Policy]').content.slice(0, 40)",
            ),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert (
        v["n"] == "12 of 12 pages"
        and v["typed"] == ["Series", "Limits and continuity"]
        and v["chats"] == ["Cache design chat", "An empty chat"]
    )
    assert (
        v["rd"][:3] == ["Cache design chat", False, True]
        and v["rd"][3] == "obsidian://open?vault=My%20Vault&file=chat-cache.md"
    )
    assert v["tag"] == "1 of 12 pages" and v["calls"] == [] and v["resources"] == []
    assert v["meta"].startswith("default-src 'none'; script-src")
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 1


# ---- 13. the P2-2 helper: axe, forced colours, contrast, dark, reflow at 320 and 200 % on the Library with the reader open ----

OPEN_ROW = (
    "document.querySelector('#ltable tbody tr:nth-child({n}) .linkbtn').click(); await sleep(500);"
)


A11Y_STATES = {
    "library": ("lib", "await sleep(300);"),
    "empty": ("empty", "await sleep(300);"),
    "reader-note": ("lib", OPEN_ROW.format(n=1)),
    "reader-concept": ("lib", OPEN_ROW.format(n=3)),
    "reader-chat": (
        "chats",
        "document.querySelector('#lpresets [data-k=chat]').click(); await sleep(300);"
        + OPEN_ROW.format(n=1)
        + "await sleep(400);",
    ),
    "chips": (
        "lib",
        OPEN_ROW.format(n=3)
        + "document.querySelector('#rd-tags button').click(); await sleep(300); document.querySelector('#llobe').focus();",
    ),
    "hostile": ("evil", OPEN_ROW.format(n=1)),
}


def a11y_home(kind: str) -> list:
    if kind == "empty":
        return app(lib_home([], clusters=[]))
    if kind == "chats":
        return app(lib_home(CHATS), FROM)
    if kind == "evil":
        return app(lib_home([EVIL, *P]))
    return app()


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(A11Y_STATES))
def test_the_library_and_the_reader_pass_the_accessibility_helper(tmp_path, url, state):
    kind, js = A11Y_STATES[state]
    setup = (
        "(async () => { "
        + TIME
        + " document.querySelector('#tab-library').click(); await sleep(500); "
        + js
        + " })()"
    )
    rep = check_a11y(
        url,
        tmp_path,
        ready_js="!!document.querySelector('#view-home h1')",
        init=a11y_home(kind),
        setup=setup,
    )
    assert rep["problems"] == [], rep["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_library_and_reader_pass_the_accessibility_helper(tmp_path):
    setup = (
        "(async () => { "
        + TIME
        + " document.querySelector('#tab-library').click(); await sleep(500); "
        + OPEN_ROW.format(n=3)
        + " })()"
    )
    rep = check_a11y(
        snap(tmp_path, lib_home(CHATS)),
        tmp_path,
        ready_js="!!document.querySelector('#view-home h1')",
        setup=setup,
    )
    assert rep["problems"] == [], rep["problems"]


# ---- the screenshots (KEEPFOLD_SHOTS=<folder>; default D:/tmp/pt/d3lib-shots) ----

SCHEMES = {
    "light": [("prefers-color-scheme", "light"), ("forced-colors", "none")],
    "dark": [("prefers-color-scheme", "dark"), ("forced-colors", "none")],
    "forced": [("prefers-color-scheme", "light"), ("forced-colors", "active")],
}


def shots(
    tmp_path,
    url,
    home,
    name,
    pre,
    extra="",
    schemes=("light", "dark", "forced"),
    sizes=((1440, 900), (320, 700)),
):
    SHOTS.mkdir(parents=True, exist_ok=True)
    steps = list(pre)
    for scheme in schemes:
        for w, h in sizes:
            steps += [
                {"op": "media", "features": [{"name": n, "value": v} for n, v in SCHEMES[scheme]]},
                {"op": "viewport", "w": w, "h": h},
                wait(500),
                {"op": "eval", "js": "window.scrollTo(0, 0); 1"},
                wait(150),
                {"op": "shot", "path": str(SHOTS / f"{name}-{scheme}-{w}.png")},
            ]
    out = run(tmp_path, url, steps, init=app(home, extra))
    assert out["errors"] == [], (name, out["errors"])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url, demo):
    many = [
        page(
            f"p/{i:03d}",
            f"Page {i:03d}",
            cluster=["c1", "c2"][i % 2],
            date=f"2026-01-{1 + i % 28:02d}",
            updated=f"2026-02-{1 + i % 28:02d}",
            summary="A short summary of the page.",
        )
        for i in range(230)
    ]
    long_evil = page(
        "evil/long",
        HOSTILE + " " + "A very long hostile title that keeps going and going " * 3,
        summary=HOSTILE + " " + "A long summary. " * 12,
        tags=[HOSTILE, "calculus"],
        props={
            "note": HOSTILE,
            "aliases": ["one", "two"],
            "very-long-property-name-without-spaces": "x" * 120,
        },
        date="2026-12-12",
        updated="2026-12-12",
        body=f"before ![x](y) after [a](javascript:window.__pwn=2) {HOSTILE}\n\n"
        + ("A long paragraph of the hostile note that keeps going. " * 25 + "\n\n") * 6
        + f"> {HOSTILE}\n\n| a | b |\n|---|---|\n| {HOSTILE} | "
        + "w" * 90
        + " |\n",
    )
    lib = [READY, tab("library"), until("!!document.querySelector('#ltable')"), wait(300)]
    row = lambda n: click(f"#ltable tbody tr:nth-child({n}) .linkbtn")  # noqa: E731
    states = [
        ("library", lib_home(), "", lib),
        (
            "search",
            lib_home(),
            "",
            lib + [E("s", A("setv('#lq', 'series'); await sleep(350); return 1; "))],
        ),
        (
            "no-match",
            lib_home(),
            "",
            lib + [E("s", A("setv('#lq', 'no page has this'); await sleep(350); return 1; "))],
        ),
        (
            "no-pages",
            lib_home([], clusters=[]),
            "",
            lib[:2] + [until("!!document.querySelector('.lib-empty')")],
        ),
        (
            "chips",
            lib_home(),
            "",
            lib
            + [
                row(3),
                U("o", RDR),
                click("#rd-tags button"),
                click("#reader .dbtn"),
                click("#ltable tbody tr .lib-topic"),
                wait(300),
            ],
        ),
        ("foot", lib_home(many), "", lib),
        ("reader-note", lib_home(), "", lib + [row(1), U("o", RDR), wait(300)]),
        ("reader-concept", lib_home(), "", lib + [row(3), U("o", RDR), wait(300)]),
        (
            "reader-chat",
            lib_home(CHATS),
            FROM,
            lib
            + [
                click("#lpresets [data-k=chat]"),
                row(1),
                U("o", RDR),
                U("b", "!!document.querySelector('#rd-from li')"),
                wait(300),
            ],
        ),
        ("reader-hostile", lib_home([long_evil, *P]), "", lib + [row(1), U("o", RDR), wait(300)]),
        (
            "reader-over-home",
            lib_home(),
            "",
            [
                READY,
                E("o", "document.querySelector('#tab-home').focus(); 1"),
                *OPEN_PAL,
                *type_text("series", settle=False),
                key("Enter", "Enter", 13),
                U("o2", RDR),
                wait(300),
            ],
        ),
        (
            "private",
            lib_home(),
            RELOCK,
            lib
            + [
                click("button[aria-label='Show private items']"),
                U("u", TITLES + ".length === 11"),
                row(1),
                U("o", RDR),
                wait(300),
            ],
        ),
        (
            "relocked",
            lib_home(),
            RELOCK,
            lib
            + [
                click("button[aria-label='Show private items']"),
                U("u", TITLES + ".length === 11"),
                row(1),
                U("o", RDR),
                E(
                    "f",
                    "window.__stub['/api/home/version'] = { v: 'v1', private: false, update: null }; 1",
                ),
                U("c", "!" + RDR, 9000),
                wait(2500),
            ],
        ),
    ]
    for name, data, extra, pre in states:
        shots(tmp_path, url, data, name, pre, extra)
    # the brain tab: the reader over it, and the topic inspector
    to3d = [READY, U("b", BRAIN), tab("brain"), wait(1200)]
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = run(
        tmp_path,
        url,
        to3d
        + [
            wait(500),
            click("#outline li.lobe > .ti"),
            until("!!document.querySelector('#inspector')"),
            wait(500),
            {"op": "shot", "path": str(SHOTS / "topic-inspector-light-1440.png")},
            click("#inspector ul button"),
            U("o", RDR),
            wait(500),
            {"op": "shot", "path": str(SHOTS / "reader-over-brain-light-1440.png")},
        ],
        init=[STUB, serve(demo) + BRAIN_APP],
    )
    assert out["errors"] == []
    for scheme in ("dark", "forced"):
        shots(
            tmp_path,
            url,
            demo,
            "topic-inspector",
            to3d
            + [
                wait(500),
                click("#outline li.lobe > .ti"),
                until("!!document.querySelector('#inspector')"),
                wait(500),
            ],
            BRAIN_APP,
            schemes=(scheme,),
        )


H1S = [
    page("n/same", "Series", body="# series \n\nBody text.\n\n# Series\n\nlater"),
    page("n/diff", "Sequences", body="# Series\n\nBody text."),
    page("n/second", "Maths", body="Intro first.\n\n# Maths\n\nlater"),
    page("n/hostile", "<b>x</b>", body="# <b>x</b>\n\n" + HOSTILE),
]


RBODY = "[...document.querySelectorAll('#rd-md h4.md-h1')].map((h) => h.textContent)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_dl3_the_reader_drops_a_leading_h1_equal_to_the_title_only(tmp_path, url):
    def read(i):
        return [
            *LIBTAB,
            E(
                "t",
                "[...document.querySelectorAll('#ltable tbody tr')].map((r) => r.querySelector('.lib-ttl .linkbtn').textContent)",
            ),
            E(
                "o",
                f"(() => {{ [...document.querySelectorAll('#ltable .linkbtn')].find((b) => b.textContent === {json.dumps(i)}).click(); return 1; }})()",
            ),
            U("r", RDR),
            E("h1s", RBODY),
            E("body", "document.querySelector('#rd-md').textContent"),
            E("pwn", "[window.__pwn, document.querySelectorAll('#reader img').length]"),
        ]

    res = {}
    for t in ("Series", "Sequences", "Maths", "<b>x</b>"):
        out = run(tmp_path, url, read(t), init=app(lib_home(H1S)))
        res[t] = out["by"]
        clean(out)
    assert (
        res["Series"]["h1s"] == ["Series"] and "Body text." in res["Series"]["body"]
    )  # the leading one went, the later equal one stays
    assert res["Sequences"]["h1s"] == ["Series"]  # a different stays
    assert res["Maths"]["h1s"] == ["Maths"]  # only the first block
    assert (
        res["<b>x</b>"]["h1s"] == []
        and "<img" in res["<b>x</b>"]["body"]
        and res["<b>x</b>"]["pwn"] == [None, 0]
    )  # still text


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_dl4_the_library_table_stacks_under_600_px_and_keeps_its_columns_from_600_up(tmp_path, url):
    longsum = "A long summary that must wrap and never be cut at the sheet edge. " * 4
    home = lib_home(
        [
            page(
                "n/long",
                "A note with a long summary",
                summary=longsum,
                date="2026-12-05",
                updated="2026-12-06",
                source="Obsidian",
            ),
            *P,
        ]
    )
    probe = (
        "(() => { const tr = document.querySelector('#ltable tbody tr'), r = (e) => e.getBoundingClientRect(), t = r(tr.querySelector('.lib-ttl .linkbtn')), s = r(tr.querySelector('.lib-sum')),"
        " m = [...tr.querySelectorAll('td')].filter((c) => getComputedStyle(c).display !== 'none' && c.matches(':nth-child(1), :nth-child(3), :nth-child(4)')), d = r(m[0]);"
        " const sum = tr.querySelector('.lib-sum'); const cs = getComputedStyle(sum);"
        " return { sw: document.documentElement.scrollWidth, iw: innerWidth, tblSw: document.querySelector('#ltable').scrollWidth <= document.querySelector('#ltable').clientWidth,"
        " order: t.top < s.top && s.bottom <= d.top + 1, sameLine: m.every((c) => Math.abs(r(c).top - d.top) < 8), meta: m.map((c) => getComputedStyle(c, '::after').content), cells: m.length,"
        " sum: [cs.display, cs.overflow, sum.scrollHeight <= sum.clientHeight + 1, Math.round(r(sum).right) <= innerWidth], cut: Math.round(r(tr).right) <= innerWidth,"
        " theadHidden: r(document.querySelector('#ltable thead')).width <= 1, ths: document.querySelectorAll('#ltable thead th').length, hidden56: [...tr.querySelectorAll('td')].slice(4).every((c) => getComputedStyle(c).display === 'none'),"
        " link: tr.querySelectorAll('a, .linkbtn').length, name: tr.querySelector('.lib-ttl .linkbtn').textContent, meta_text: m.map((c) => c.textContent.trim()) }; })()"
    )
    wide = (
        "(() => { const t = document.querySelector('#ltable table'), ths = [...t.querySelectorAll('thead th')].map((h) => Math.round(h.getBoundingClientRect().top)), tr = t.querySelector('tbody tr');"
        " return [getComputedStyle(t).display, getComputedStyle(tr).display, ths.every((x) => x === ths[0]), [...t.querySelectorAll('thead th')].map((h) => h.textContent), t.querySelectorAll('thead button').length, tr.children.length]; })()"
    )
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            {"op": "viewport", "w": 320, "h": 700},
            wait(150),
            E("n320", probe),
            {"op": "viewport", "w": 599, "h": 700},
            wait(150),
            E("n599", probe),
            {"op": "viewport", "w": 600, "h": 700},
            wait(150),
            E("w600", wide),
            {"op": "viewport", "w": 1440, "h": 900},
            wait(150),
            E("w1440", wide),
            {"op": "viewport", "w": 320, "h": 700},
            wait(150),
            click("#ltable tbody tr:nth-child(2) .linkbtn"),
            U("o", RDR),
            E("sw_reader", "document.documentElement.scrollWidth <= innerWidth"),
        ],
        init=app(home),
    )
    v = out["by"]
    for k in ("n320", "n599"):
        r = v[k]
        assert r["sw"] <= r["iw"] and r["tblSw"] and r["cut"], (
            r
        )  # no sideways scroll, in the page or the table
        assert r["order"] and r["sameLine"] and r["cells"] == 3 and r["hidden56"], r
        assert (
            r["meta"][0] == '","'
            and r["meta"][1] == '","'
            and r["meta_text"][0] == "5 Dec 2026"
            and r["meta_text"][1] == "Note"
            and "·" not in "".join(r["meta_text"])
        ), r
        assert (
            r["sum"][0] == "block"
            and r["sum"][1] == "visible"
            and r["sum"][2] is True
            and r["sum"][3] is True
        ), r  # wraps in full, never cut
        assert (
            r["theadHidden"]
            and r["ths"] == 6
            and r["link"] == 1
            and r["name"] == "A note with a long summary"
        )  # headers kept for readers; one link per row
    assert v["sw_reader"] is True
    for k in ("w600", "w1440"):
        assert (
            v[k][:3] == ["table", "table-row", True]
            and v[k][3] == ["Date", "Title", "Kind", "Topic", "Source", "Updated"]
            and v[k][4] == 3
            and v[k][5] == 6
        ), v[k]
    clean(out)


# ---- P4B critique fixes (DL1-DL4) ----

SLOTTED = lib_home(brain={"lobes": [{"id": "c1", "slot": 1}]})


DOT = "(e) => { const s = getComputedStyle(e); return [e.className, s.backgroundColor, s.borderTopWidth, s.borderTopColor, s.borderRadius, s.width, s.height, s.forcedColorAdjust]; }"


def test_dl2_one_topic_swatch_component_in_home_the_library_and_the_reader():
    ui = (SRC / "home" / "ui.tsx").read_text(encoding="utf-8")
    assert "export const TopicDot" in ui and ui.count("<TopicDot") == 2  # both of RegionChip's dots
    for f in ("library/Library.tsx", "reader/Reader.tsx"):
        src = (SRC / f).read_text(encoding="utf-8")
        assert "<TopicDot" in src and "ti-sw" not in src and "rdot" not in src


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_dl2_the_library_chip_and_the_reader_chip_draw_the_same_dot_and_an_unfiled_topic_a_ring(
    tmp_path, url
):
    pick = f"(() => {{ const f = {DOT}; return (sel) => f(document.querySelector(sel)); }})()"
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            E("lib", f"({pick})('#ltable tbody tr .lib-topic .rdot')"),
            E("libN", "document.querySelectorAll('#ltable .lib-topic .ti-sw').length"),
            click("#ltable tbody tr .linkbtn"),
            U("o", RDR),
            E("rd", f"({pick})('#reader .chip-region .rdot')"),
            E(
                "cnt",
                "document.querySelectorAll('#ltable .lib-topic .rdot:not(.rdot-none)').length",
            ),
        ],
        init=app(SLOTTED),
    )
    v = out["by"]
    same = lambda d: [d[i] for i in (0, 1, 2, 4, 5, 6, 7)]  # noqa: E731  (a 0 px border's colour does not draw)
    assert v["libN"] == 0 and same(v["lib"]) == same(v["rd"]), (v["lib"], v["rd"])
    assert (
        v["lib"][0] == "rdot" and v["lib"][1] != "rgba(0, 0, 0, 0)"
    )  # the slot colour fills the dot (size and radius are catalogue.css's rdot, shared with Home)
    assert v["lib"][7] == "none" and v["cnt"] >= 1  # forced colours keep it visible
    clean(out)
    out = run(
        tmp_path,
        url,
        [*LIBTAB, E("ring", f"({pick})('#ltable tbody tr .lib-topic .rdot')")],
        init=app(),
    )  # no slot: the unfiled ring
    ring = out["by"]["ring"]
    assert ring[0] == "rdot rdot-none" and ring[2] != "0px" and ring[1] == "rgba(0, 0, 0, 0)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_quick_capture_boxs_hit_opens_the_reader_from_the_address(tmp_path, url):
    # The desktop app loads /?t=…#read=<id>; the reader opens once the pages are in, the address goes back to a section
    out = run(
        tmp_path,
        url + "#read=notes%2Fseries",
        [
            until(RDR),
            E("h2", RH2 + ".textContent"),
            E("body", READER),
            E("hash", "location.hash"),
            ESC,
            U("closed", "!" + RDR),
            {"op": "goto", "url": url + "#read=nope"},
            READY,
            wait(400),
            E("none", RDR),
            E("hash2", "location.hash"),
        ],
        init=[STUB, serve(rich_home()) + HOME_APP + BRAIN_APP],
    )
    v = out["by"]
    assert v["h2"] == "Series" and v["body"] == "notes/series" and v["hash"] == "#home"
    assert v["none"] is False and v["hash2"] == "#home"  # an id that is not there opens nothing
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_hash_set_on_the_open_page_opens_the_reader_with_no_reload(tmp_path, url):
    # The desktop window sets the hash of the page it has (quick capture hit): no load, the reader opens, the address goes back to a section
    out = run(
        tmp_path,
        url,
        [
            READY,
            E("mark", "window.__same = 1; location.hash = '#read=notes%2Fseries'; 1"),
            until(RDR),
            E("h2", RH2 + ".textContent"),
            E("hash", "[location.hash, window.__same]"),
        ],
        init=[STUB, serve(rich_home()) + HOME_APP + BRAIN_APP],
    )
    v = out["by"]
    assert v["h2"] == "Series" and v["hash"] == [
        "#home",
        1,
    ]  # the page was not reloaded: its own variable is still there
    clean(out)


# The Library page left the dashboard (its rows join the Brain list). The tests below drove that
# page and wait for its successor; the source checks and the ones that need no page of it stay live.
_MOVED = "the page moved out of the dashboard; the builder of its successor ports this test"


_KEEP = [
    "test_every_opener_goes_through_the_reader_bus_and_no_d3_placeholder_is_left",
    "test_no_html_sink_and_no_fetch_in_the_brain_list_and_the_reader_source",
    "test_the_quick_capture_boxs_hit_opens_the_reader_from_the_address",
    "test_a_hash_set_on_the_open_page_opens_the_reader_with_no_reload",
]


for _name, _fn in list(globals().items()):
    if _name.startswith("test_") and _name not in _KEEP:
        globals()[_name] = pytest.mark.skip(reason=_MOVED)(_fn)
