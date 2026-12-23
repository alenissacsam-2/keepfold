# ruff: noqa: E501, F811
"""Home's People tile in the real browser: who matters now (named in the notes of this week, not the page a night run touched last),
the reason line, and hiding a person from Home with Undo, kept in the browser's storage. The ranking itself is tested in web/scripts/home.test.mjs."""

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    E,
    run,
    url,
)
from _web_dash_home_tiles_helpers import HOME, TOAST, student
from _web_shell_helpers import until, wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import TODAY, app
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

NAMES = "[...document.querySelectorAll('.hm-people .hm-open')].map((e) => e.textContent)"
WHY = "[...document.querySelectorAll('.hm-people .hm-when')].map((e) => e.textContent)"


def person(i: str, title: str) -> dict:
    return {
        "id": i,
        "title": title,
        "kind": "person",
        "summary": f"{title} summary",
        "body": "",
        "links": [],
        "updated": TODAY,
        "date": None,
        "cluster": None,
    }


def note(i: str, body: str) -> dict:
    return {
        "id": i,
        "title": i,
        "kind": "note",
        "summary": "",
        "body": body,
        "links": [],
        "updated": TODAY,
        "date": TODAY,
        "cluster": None,
    }


def home_with_people() -> dict:
    d = student()
    d["pages"] = [
        *d["pages"],
        person(
            "aditya", "Aditya"
        ),  # first in the list, touched today by a night run, named nowhere
        person("meera", "Meera Nair"),
        person("rohan", "Rohan"),
        note("n1", "Went through graphs with Meera Nair."),
        note("n2", "Meera shared her notes."),
        note("n3", "Asked Rohan about the lab."),
    ]
    return d


def test_people_are_ranked_by_who_the_notes_name_and_say_why(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [until(HOME), wait(400), E("names", NAMES), E("why", WHY)],
        init=app(home_with_people()),
    )
    v = out["by"]
    assert v["names"] == [
        "Meera Nair",
        "Rohan",
    ]  # Aditya, named nowhere, is left out while anyone is named
    assert v["why"] == ["In 2 notes this week", "In 1 note this week"]
    assert out["errors"] == [] and out["csp"] == []


def test_a_person_can_be_hidden_from_home_undone_and_it_stays_after_a_reload(tmp_path, url):
    hide = "document.querySelector('.hm-people li:first-child .hm-hide').click()"
    undo = "[...document.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Undo').click()"
    store = "localStorage.getItem('keepfold.home.hidden-people')"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("hide", hide),
            wait(400),
            E("hidden", NAMES),
            E("stored", store),
            E("toast", TOAST),
            E("link", "!!document.querySelector('.hm-people-show')"),
            E("undo", undo),
            wait(400),
            E("back", NAMES),
            E("cleared", store),
            E("hide2", hide),
            wait(300),
            {"op": "reload"},
            until(HOME),
            wait(400),
            E("after", NAMES),
            E("show", "document.querySelector('.hm-people-show').click()"),
            wait(400),
            E("shown", NAMES),
        ],
        init=app(home_with_people()),
    )
    v = out["by"]
    assert v["hidden"] == ["Rohan"] and v["stored"] == '["meera"]'
    assert "Meera Nair is hidden from Home." in v["toast"] and v["link"] is True
    assert v["back"] == ["Meera Nair", "Rohan"] and v["cleared"] is None
    assert v["after"] == ["Rohan"]  # the choice survives a reload
    assert v["shown"] == ["Meera Nair", "Rohan"]
    assert out["errors"] == [] and out["csp"] == []
