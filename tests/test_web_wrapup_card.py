# ruff: noqa: E501, F811
"""Wrap-up's 12-week grid and the "Your year in Keepfold" share card in the real browser: the grid's
cells, labels, steps, keys and 430 px fit; the card's canvas draws only the allowed texts, exports a PNG
with no text chunks and saves it through a blob: link under the app's CSP, and 50 private strings seeded
in the vault reach neither the card's texts nor the dialog. The folds are test_activity.py."""

import base64
import json
import struct
from datetime import UTC, date, datetime

import pytest
from _web_needs_helpers import QUIET, N, clean, play, stub, tonight
from _web_shell_helpers import click, ev, live, until, url  # noqa: F401  (fixtures)
from test_activity import add, kept, reviews, seed_private
from test_app import fakes  # noqa: F401  (a fixture)

from keepfold import activity
from keepfold.events import EventLog, local_day
from keepfold.vault import Vault

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

TODAY = date(2026, 12, 24)  # a Thursday
CARD = {
    "year": 2026,
    "kept": 1234,
    "solid": 12,
    "days_active": 45,
    "reviews": 678,
    "grid": [0, 1, 2, 3] * 20 + [2],
}
ALLOWED = {
    "2026",
    "1234",
    "12",
    "45",
    "678",
    "memories kept",
    "topics Solid",
    "days active",
    "reviews done",
}

# every text the card draws, and every saved link
HOOKS = """
window.__texts = []; window.__dl = [];
const fill = CanvasRenderingContext2D.prototype.fillText;
CanvasRenderingContext2D.prototype.fillText = function (t, ...r) { window.__texts.push(String(t)); return fill.call(this, t, ...r); };
const click = HTMLAnchorElement.prototype.click;
HTMLAnchorElement.prototype.click = function () { window.__dl.push([this.href.slice(0, 5), this.download]); return click.call(this); };
"""
OPEN = "[...document.querySelectorAll('button')].find((b) => b.textContent === 'Make a share card').click(); 0"
DRAWN = "!!document.querySelector('.sc-canvas') && window.__texts.length >= 9"


def seeded_grid() -> dict:
    """A 12-week payload over every step: a day's counts rise with its place in the run."""
    first = activity.grid({}, TODAY)
    days = []
    for i, c in enumerate(first):
        n = {"kept": i % 5 * 2, "reviews": i % 3, "lessons": int(i % 11 == 0)}
        days.append({**c, **n, "level": activity.level(sum(n.values()))})
    return {"today": TODAY.isoformat(), "weeks": 12, "days": days}


def chunks(png: bytes) -> list[str]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    out, at = [], 8
    while at < len(png):
        size, kind = struct.unpack(">I4s", png[at : at + 8])
        out.append(kind.decode())
        at += 12 + size
    return out


def page(tmp_path, url, steps, **cfg):
    return play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            stub("/api/activity", seeded_grid()),
            stub("/api/share-card", CARD),
            *QUIET,
            {"op": "reload"},
            until("!!document.querySelector('#activity .wa-c[role=gridcell]')", 8000),
            *steps,
        ],
        init=[HOOKS],
        **cfg,
    )


GRID = """(() => {
  const cells = [...document.querySelectorAll('#activity [role=gridcell]')];
  const grid = document.querySelector('#activity .wa-grid').getBoundingClientRect();
  return {
    n: cells.length, future: document.querySelectorAll('#activity .wa-c[data-future]').length,
    stops: cells.filter((c) => c.tabIndex === 0).map((c) => c.dataset.day),
    last: document.querySelector("[data-day='2026-12-24']").getAttribute('aria-label'), first: document.querySelector("[data-day='2026-10-05']").getAttribute('aria-label'),
    months: [...document.querySelectorAll('#activity .wa-m')].map((m) => m.textContent).filter(Boolean),
    weekdays: [...document.querySelectorAll('#activity .wa-wd')].map((m) => m.textContent).filter(Boolean),
    steps: [...new Set(cells.map((c) => c.dataset.l))].sort(),
    paint: [0, 1, 2, 3].map((l) => getComputedStyle(document.querySelector(`#activity .wa-grid [data-l="${l}"]`)).backgroundColor),
    heat: [1, 2, 3].map((l) => getComputedStyle(document.documentElement).getPropertyValue('--heat-' + l).trim()),
    fit: [document.documentElement.scrollWidth, innerWidth, grid.right, grid.left],
  };
})()"""


@pytest.mark.parametrize(
    ("scheme", "heat"),
    [("light", ["#5ab8aa", "#1f9d8f", "#005f56"]), ("dark", ["#256f66", "#2f9f93", "#69d8ca"])],
)
def test_the_grid_is_12_weeks_of_days_in_four_fixed_steps(tmp_path, url, scheme, heat):
    out = page(tmp_path, url, [N("g", GRID)], scheme=scheme)
    g = out["n"]["g"]
    assert (
        g["n"] == 81 and g["future"] == 3
    )  # Monday of week one to Thursday; Friday to Sunday have no cell yet
    assert g["stops"] == ["2026-12-24"] and g["steps"] == ["0", "1", "2", "3"]
    assert (
        g["first"] == "Mon 5 Oct: 0 kept, 0 reviews, 1 lesson"
        and g["last"] == "Thu 24 Dec: 0 kept, 2 reviews"
    )
    assert g["months"] == ["Oct", "Nov", "Dec"] and g["weekdays"] == ["Mon", "Wed", "Fri"]
    assert (
        len(set(g["paint"])) == 4 and g["heat"] == heat
    )  # one hue, the validated steps of the scheme
    assert g["fit"][0] <= g["fit"][1]
    clean(out)


def test_the_grid_fits_430_px_and_the_arrow_keys_walk_the_days(tmp_path, url):
    out = page(
        tmp_path,
        url,
        [
            N("fit", GRID),
            ev("document.querySelector(\"[data-day='2026-12-24']\").focus(); 0"),
            {"op": "key", "key": "ArrowLeft", "code": "ArrowLeft", "vk": 37},
            N("left", "document.activeElement.dataset.day"),
            {"op": "key", "key": "ArrowUp", "code": "ArrowUp", "vk": 38},
            N("up", "document.activeElement.dataset.day"),
            {"op": "key", "key": "ArrowDown", "code": "ArrowDown", "vk": 40},
            {"op": "key", "key": "ArrowDown", "code": "ArrowDown", "vk": 40},
            N("down", "document.activeElement.dataset.day"),
            until(
                "[...document.querySelectorAll('.tip')].some((t) => t.textContent === document.activeElement.getAttribute('aria-label'))",
                3000,
            ),  # the tip says what the label says
            N(
                "tab",
                "[...document.querySelectorAll('#activity [role=gridcell]')].filter((c) => c.tabIndex === 0).length",
            ),
        ],
        width=430,
        height=900,
    )
    n = out["n"]
    assert (
        n["fit"]["fit"][0] <= 430 and n["fit"]["fit"][2] <= 430 and n["fit"]["fit"][3] >= 0
    )  # no horizontal scroll
    assert (n["left"], n["up"], n["down"]) == (
        "2026-12-17",
        "2026-12-16",
        "2026-12-18",
    )  # a week back, a day up, two days down
    assert n["tab"] == 1  # one tab stop
    clean(out)


def test_the_card_draws_only_allowed_texts_exports_a_clean_png_and_saves_it(tmp_path, url):
    steps = [
        ev(OPEN),
        until(DRAWN, 8000),
        N("texts", "window.__texts"),
        N("png", "document.querySelector('.sc-canvas').toDataURL('image/png')"),
        N(
            "corner",
            "Array.from(document.querySelector('.sc-canvas').getContext('2d').getImageData(4, 4, 1, 1).data).slice(0, 3)",
        ),
        N("bg", "getComputedStyle(document.documentElement).getPropertyValue('--cardbg').trim()"),
        N("scale", "document.querySelector('.sc-canvas').getBoundingClientRect().width <= 352 + 1"),
        ev(
            "[...document.querySelectorAll('#share-card button')].find((b) => b.textContent === 'Save image').click(); 0"
        ),
        until("window.__dl.length > 0", 4000),
        N("dl", "window.__dl"),
    ]
    for scheme, bg in (("light", (255, 253, 251)), ("dark", (30, 28, 35))):
        out = page(tmp_path, url, steps, scheme=scheme)
        n = out["n"]
        assert sorted(n["texts"]) == sorted(ALLOWED) and set(n["texts"]) == ALLOWED
        png = base64.b64decode(n["png"].split(",", 1)[1])
        assert not {"tEXt", "iTXt", "zTXt"} & set(chunks(png))  # no metadata in the picture
        assert tuple(n["corner"]) == bg  # the card follows the theme
        assert n["dl"] == [["blob:", "keepfold-2026.png"]] and n["scale"] is True
        clean(out)  # no CSP violation, no error: the download link needs no source


def test_fifty_private_strings_never_reach_the_card(tmp_path, url, live):
    words = seed_private(live.root)
    log = EventLog(Vault(live.root))
    today = date.fromisoformat(local_day(datetime.now(UTC)))
    kept(log, today, 3)
    reviews(log, today, 2)
    add(log, today, "taught", object="concept:arrays-basics")
    out = play(
        tmp_path,
        url + "#tonight",
        [
            *QUIET,
            until("!!document.querySelector('#activity .wa-c[role=gridcell]')", 8000),
            # a real click, made again until the dialog is up: the page re-draws around the button while the
            # unstubbed tonight data loads, and a script click on a button that is then replaced opens nothing
            click("#activity .wa-foot .k-btn", "!!document.querySelector('#share-card')"),
            until(DRAWN, 8000),
            N("texts", "window.__texts"),
            N(
                "dialog",
                "document.querySelector('#share-card').innerText + document.querySelector('#share-card').innerHTML",
            ),
            N("grid", "document.querySelector('#activity').innerHTML"),
        ],
        init=[HOOKS],
    )
    n = out["n"]
    seen = json.dumps([n["texts"], n["dialog"], n["grid"]], ensure_ascii=False)
    assert [w for w in words if w in seen] == []
    assert len(n["texts"]) == 9 and n["texts"][0] == str(today.year)
