# ruff: noqa: E501, F811
"""The Brain tab's "Needs you" rail (web/src/dash/brain/rails.ts, RailsView.tsx): This week, Pages with no links, Topics not linked
and Due for review, in a real headless Chrome. The fixture is the demo home with its dates, links and due days set so each list
has known contents; the expected buttons are worked out here, in plain Python, from the same data."""

import json
from datetime import date, timedelta

import pytest
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import E, U, clean, run, serve, url  # noqa: F401  (a fixture)
from test_web_dash_brain import BRAIN, CTL, READY, app, demo, tab  # noqa: F401  (demo: a fixture)
from test_web_shell import click, wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")

RAIL = "[...document.querySelectorAll('#rails h3')].map((h) => [h.textContent, [...h.nextElementSibling.children].map((li) => li.textContent)])"
ITEM = "document.querySelectorAll('#rails h3')[{g}].nextElementSibling.querySelectorAll('button')[{i}].click(); 1"
TOPICS = [
    "domain:programming",
    "you",
    "unfiled",
    "placements",
    "journal",
    "projects",
]  # the Outline's order in the demo


def _ago(day: str, n: int) -> str:
    return (date.fromisoformat(day) - timedelta(days=n)).isoformat()


@pytest.fixture(scope="module")
def known(demo) -> dict:
    """The demo home with every page 30+ days old, then: 3, 2, 1 and 1 pages of four topics touched this week (and one 8 days ago),
    seven concepts due on distinct days (one not yet, one that is not a concept), and the pages without links left as they come."""
    data = json.loads(json.dumps(demo))
    day = data["day"]
    for k, p in enumerate(data["pages"]):
        p["updated"] = _ago(day, 30 + k)
    by = {c: [p for p in data["pages"] if p["cluster"] == c] for c in TOPICS}
    for c, n in (("domain:programming", 3), ("you", 2), ("unfiled", 1), ("placements", 1)):
        for k, p in enumerate(by[c][:n]):
            p["updated"] = _ago(day, k)
    by["journal"][0]["updated"] = _ago(day, 8)  # one day too old
    for n in data["graph"]["nodes"]:
        n["next_due"] = None
    concepts = [p for p in data["pages"] if p["kind"] == "concept"]
    gn = {n["id"]: n for n in data["graph"]["nodes"]}
    for k, p in enumerate(concepts[:7]):
        gn[p["id"]]["next_due"] = _ago(day, 7 - k)
    gn[concepts[7]["id"]]["next_due"] = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    other = next(p for p in data["pages"] if p["kind"] in ("area", "domain") and p["id"] in gn)
    gn[other["id"]]["next_due"] = _ago(day, 3)
    return data


def expected(data: dict) -> list:
    """The four lists, worked out again in plain Python."""
    pages = {p["id"]: p for p in data["pages"]}
    day = date.fromisoformat(data["day"])
    size = {c: sum(p["cluster"] == c for p in pages.values()) for c in TOPICS}
    title = {lo["id"]: lo["title"] for lo in data["brain"]["lobes"]}
    week = {
        c: sum(
            0 <= (day - date.fromisoformat(p["updated"])).days <= 7
            for p in pages.values()
            if p["cluster"] == c
        )
        for c in TOPICS
    }
    hot = sorted((c for c in TOPICS if week[c]), key=lambda c: (-week[c], -size[c], title[c]))[:3]
    linked = {i: set() for i in pages}
    for p in pages.values():
        for t in p["links"]:
            if t in pages and t != p["id"]:
                linked[p["id"]].add(t)
                linked[t].add(p["id"])
    lonely = sorted(
        (p for p in pages.values() if not linked[p["id"]]),
        key=lambda p: (-date.fromisoformat(p["updated"]).toordinal(), p["title"].casefold()),
    )
    big = set(sorted(TOPICS, key=lambda c: (-size[c], title[c]))[:6])
    gap = []
    for a, b in zip(TOPICS, TOPICS[1:], strict=False):
        joined = any(
            pages[t]["cluster"] == b for i in pages if pages[i]["cluster"] == a for t in linked[i]
        )
        if a in big and b in big and not joined:
            gap.append((size[a] + size[b], a, b))
    gap.sort(key=lambda g: -g[0])
    nodes = {n["id"]: n for n in data["graph"]["nodes"]}
    due = sorted(
        (
            p
            for p in pages.values()
            if p["kind"] == "concept"
            and (nodes.get(p["id"], {}).get("next_due") or "9999") <= data["day"]
        ),
        key=lambda p: nodes[p["id"]]["next_due"],
    )
    return [
        [
            "This week",
            [f"{title[c]}, {week[c]} page{'' if week[c] == 1 else 's'} this week" for c in hot],
        ],
        [
            "Pages with no links",
            [p["title"] for p in lonely[:5]]
            + ([f"and {len(lonely) - 5} more"] if len(lonely) > 5 else []),
        ],
        [
            "Topics not linked",
            [f"{title[a]} and {title[b]} have no links between them" for _, a, b in gap[:2]],
        ],
        [
            "Due for review",
            [p["title"] for p in due[:5]] + ([f"and {len(due) - 5} more"] if len(due) > 5 else []),
        ],
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_rail_lists_what_needs_you_in_order_and_each_button_frames_what_it_names(
    tmp_path, url, known
):
    want = expected(known)
    assert [len(w[1]) for w in want] == [
        3,
        6,
        2,
        6,
    ]  # the fixture gives every list something, and two of them an "and n more"
    lonely = [p for p in known["pages"] if p["title"] == want[1][1][0]][0]["id"]
    due = [p for p in known["pages"] if p["title"] == want[3][1][0]][0]["id"]
    out = run(
        tmp_path,
        url,
        [
            READY,
            U("b", BRAIN),
            tab("brain"),
            wait(900),
            E("rail", RAIL),
            E("h2", "document.querySelector('#rails h2').textContent"),
            E(
                "btns",
                "[...document.querySelectorAll('#rails button')].every((b) => b.tagName === 'BUTTON' && b.textContent.trim())",
            ),
            E("cam0", f"{CTL}.camera"),
            E("click_week", ITEM.format(g=0, i=1)),
            U("week_done", f"{CTL}.focused === 'you' && !{CTL}.busy"),
            E(
                "week",
                f"[{CTL}.focused, document.querySelector('#all-lobes').getAttribute('aria-pressed')]",
            ),
            E("click_lonely", ITEM.format(g=1, i=0)),
            U("lonely_done", f"{CTL}.selected && !{CTL}.busy"),
            E("lonely", f"{CTL}.selected"),
            E("click_due", ITEM.format(g=3, i=0)),
            U("due_done", f"{CTL}.selected !== {json.dumps(lonely)} && !{CTL}.busy"),
            E("due", f"{CTL}.selected"),
            E("cam_due", f"window.__camDue = JSON.stringify({CTL}.camera)"),
            E("click_pair", ITEM.format(g=2, i=0)),
            # framing a pair keeps the chosen page; it moves the camera, so wait for the flight to land
            U("pair_done", f"JSON.stringify({CTL}.camera) !== window.__camDue && !{CTL}.busy"),
            E("pair", f"[{CTL}.camera, {CTL}.focused]"),
            click("[data-view='list']"),
            wait(300),
            E("in_list", "document.querySelectorAll('#rails h3').length"),
        ],
        init=app(known),
    )
    v = out["by"]
    assert v["rail"] == want and v["h2"] == "Needs you" and v["btns"] is True
    assert v["week"] == ["you", "false"]  # the second topic, framed as the Outline's click does
    assert v["lonely"] == lonely and v["due"] == due
    cam, focused = v["pair"]
    assert focused is None and cam != v["cam0"] and cam["dist"] > 0  # framed, not a topic focus
    assert v["in_list"] == 4  # shown in every view
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_pair_button_frames_the_pages_of_both_topics_together(tmp_path, url, known):
    import base64

    import numpy as np

    b = known["brain"]
    xyz = np.frombuffer(base64.b64decode(b["nodes"]["xyz"]), "<f4").reshape(-1, 3)
    at = {i: k for k, i in enumerate(b["nodes"]["ids"])}
    want = [
        at[p["id"]]
        for p in known["pages"]
        if p["cluster"] in ("domain:programming", "you") and p["id"] in at
    ]
    mid = xyz[want].mean(axis=0)
    out = run(
        tmp_path,
        url,
        [
            READY,
            U("b", BRAIN),
            tab("brain"),
            wait(900),
            E("click", ITEM.format(g=2, i=0)),
            U("done", f"!{CTL}.busy && {CTL}.camera.tx !== 0", 6000),
            wait(1500),
            E("cam", f"{CTL}.camera"),
        ],
        init=app(known),
    )
    cam = out["by"]["cam"]
    assert max(abs(cam["tx"] - mid[0]), abs(cam["ty"] - mid[1]), abs(cam["tz"] - mid[2])) < 0.5, (
        cam,
        mid.tolist(),
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_nothing_to_show_says_so_and_a_locked_home_names_no_private_page(tmp_path, url, known):
    quiet = json.loads(json.dumps(known))
    for p in quiet["pages"]:
        p["links"] = [x["id"] for x in quiet["pages"] if x is not p][:1]  # every page linked
        p["updated"] = "2020-01-01"
    for n in quiet["graph"]["nodes"]:
        n["next_due"] = None
    quiet["brain"]["lobes"] = [lo for lo in quiet["brain"]["lobes"] if lo["id"] == "you"]
    # a private page, alone and fresh: in the unlocked home it heads Pages with no links; a locked home does not hold it
    secret = {
        **quiet["pages"][0],
        "id": "secret/one",
        "title": "Secret canary page",
        "links": [],
        "updated": quiet["day"],
        "private": True,
    }
    open_home = {**quiet, "pages": quiet["pages"] + [secret]}
    steps = [
        READY,
        U("b", BRAIN),
        tab("brain"),
        wait(900),
        E("text", "document.querySelector('#rails').textContent"),
        E("h3", "document.querySelectorAll('#rails h3').length"),
    ]
    locked = run(tmp_path, url, steps, init=app(quiet))["by"]
    unlocked = run(tmp_path, url, steps, init=app(open_home))["by"]
    assert locked["text"] == "Needs youNothing needs you right now." and locked["h3"] == 0
    assert "Secret canary page" not in locked["text"] and "Secret canary page" in unlocked["text"]
