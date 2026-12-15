# ruff: noqa: E501, F811
"""G19 S3: the Language row on Status. A temp language dir holds a fully covered fake `hi`; picking it
reloads the page in Hindi, and "Same as ..." clears `app.language`."""

from __future__ import annotations

import json

import pytest
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import READY, STUB, click, ev, live, run_page, until, url  # noqa: F401  (url and live are fixtures)

from keepfold import i18n
from keepfold.app import desktop

pytestmark = pytest.mark.usefixtures("home", "fakes")
HI = {"This computer": "यह कंप्यूटर", "Language": "भाषा", "machine draft": "मशीनी मसौदा"}


@pytest.fixture
def langs(tmp_path, monkeypatch):
    d = tmp_path / "i18n"
    d.mkdir()
    for code in ("en", "hi", "ml"):
        meta = json.loads((i18n.DIR / f"{code}.json").read_text(encoding="utf-8"))["@meta"]
        meta["coverage"] = "full" if code != "ml" else "partial"
        (d / f"{code}.json").write_text(
            json.dumps({"@meta": meta, **(HI if code == "hi" else {})}, ensure_ascii=False),
            encoding="utf-8",
        )
    (d / "keys.json").write_text(json.dumps({k: {"where": ["app"]} for k in HI}), encoding="utf-8")
    monkeypatch.setattr(i18n, "DIR", d)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_picking_a_language_reloads_in_it_and_same_as_this_computer_clears_the_choice(
    tmp_path, url, langs
):
    status = {
        "rows": [],
        "first_run": False,
        "update": None,
        "whats_new": {"show": [], "current": None},
        "land": "status",
    }
    init = [STUB, f"window.__stub['/api/status'] = {json.dumps(status)}; 0"]
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('#language')", 8000),
            click("#language"),
            until("document.querySelectorAll('.select-item').length >= 3"),
            ev(
                "[...document.querySelectorAll('.select-item')].map((o) => [o.getAttribute('lang'), o.textContent])"
            ),
            click(".select-item[lang=hi]"),
            until(
                "document.documentElement.lang === 'hi' && !!document.querySelector('#computer')?.textContent.includes('यह कंप्यूटर')",
                20000,
            ),
            ev(
                "[document.documentElement.lang, !!document.querySelector('#computer')?.textContent.includes('यह कंप्यूटर')]"
            ),
        ],
        init=init,
    )
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    assert out["vals"][2] is True and out["vals"][4] is True  # the waits held
    opts, hi = out["vals"][3], out["vals"][5]
    assert opts[0][0] in (None, "") and opts[0][1].startswith("Same as")
    by = {c: t for c, t in opts if c}
    assert by["en"] == "English" and "machine draft" in by["hi"] and "Hindi" in by["hi"]
    assert hi[0] == "hi" and hi[1] is True
    assert desktop._app_cfg().get("language") == "hi"
    run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('#language')", 8000),
            click("#language"),
            until("document.querySelectorAll('.select-item').length >= 3"),
            click(".select-item:not([lang])"),
            until("document.documentElement.lang === 'en'", 15000),
        ],
        init=init,
    )
    assert "language" not in desktop._app_cfg()


# ---- done bar 5 and 6: the real Hindi table, end to end ----

SECTION_TITLES = [
    "Today’s wrap-up",
    "Setup",
    "Chat",
    "Status",
    "Needs you",
    "What AI apps were told",
    "Connect AI apps",
    "Local model",
    "Browsing",
    "Dashboard and notes folder",
    "About you",
]
DASH_TABS = [
    "Home",
    "Brain",
    "Library",
    "You",
    "Timeline",
    "Ideas",
    "Study",
    "Help",
]  # the order of the ids in the page script


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_choosing_hindi_in_status_switches_the_whole_app_and_same_as_this_computer_returns_to_english(
    tmp_path, url, live
):
    hi = json.loads((i18n.DIR / "hi.json").read_text(encoding="utf-8"))
    status = {
        "rows": [],
        "first_run": False,
        "update": None,
        "whats_new": {"show": [], "current": None},
        "land": "status",
    }
    init = [STUB, f"window.__stub['/api/status'] = {json.dumps(status)}; 0"]
    face = "[...document.fonts].filter((f) => f.family.replace(/\"/g, '') === 'Anek Devanagari').map((f) => f.status)"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('#language')", 8000),
            click("#language"),
            until("document.querySelectorAll('.select-item').length >= 3"),
            click(".select-item[lang=hi]"),
            until(
                "document.documentElement.lang === 'hi' && !!document.querySelector('.rail')", 20000
            ),
            until("document.fonts.status === 'loaded'", 8000),
            ev(
                "[document.documentElement.lang, document.documentElement.dataset.script, document.documentElement.dir, document.querySelector('.rail').textContent, document.querySelector('main h1').textContent, "
                + face
                + "]"
            ),
            {"op": "goto", "url": url.split("/manage")[0] + "/?t=" + live.token},
            until("!!document.querySelector('#tab-home')", 20000),
            until("document.fonts.status === 'loaded'", 8000),
            ev(
                "[document.documentElement.lang, document.documentElement.dataset.script, ...['home', 'brain', 'library', 'you', 'timeline', 'ideas', 'study', 'help'].map((t) => (document.querySelector('#tab-' + t) || {}).textContent), "
                + face
                + "]"
            ),
        ],
        init=init,
    )
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    lang, script, direction, rail, h1, faces = out["vals"][5]
    assert (lang, script, direction) == ("hi", "indic", "ltr")
    assert all(hi[s] in rail for s in SECTION_TITLES), [
        s for s in SECTION_TITLES if hi[s] not in rail
    ]  # the rail reads from the table
    assert (
        h1 == hi["Status"] and "loaded" in faces
    )  # a heading from the table; Anek Devanagari is in use
    dlang, dscript, *tabs, dfaces = out["vals"][8]
    assert (dlang, dscript) == ("hi", "indic") and "loaded" in dfaces
    shown = {k: t for k, t in zip(DASH_TABS, tabs, strict=True) if t}
    assert len(shown) >= 7 and all(t == hi[k] for k, t in shown.items()), (
        shown
    )  # the tabs read from the table (Study is for students only)
    assert desktop._app_cfg().get("language") == "hi"
    run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('#language')", 8000),
            click("#language"),
            until("document.querySelectorAll('.select-item').length >= 3"),
            click(".select-item:not([lang])"),
            until("document.documentElement.lang === 'en'", 15000),
        ],
        init=init,
    )
    assert "language" not in desktop._app_cfg()


def test_a_hindi_computer_with_no_choice_starts_in_hindi_and_a_choice_beats_it(live, monkeypatch):
    from test_i18n_pages import attrs, page

    monkeypatch.delenv("KEEPFOLD_LANG")  # conftest pins English
    monkeypatch.setattr(i18n, "os_languages", lambda *a, **k: ["hi-IN", "en-IN"])
    assert "language" not in desktop._app_cfg()
    for path in ("/manage", "/"):
        assert attrs(page(live, path)[0]) == (
            "hi",
            "ltr",
            "indic",
        )  # first launch: the computer's language, no setting written
    assert "language" not in desktop._app_cfg()
    desktop._merge_app(lambda a: {**a, "language": "en"})
    assert attrs(page(live, "/manage")[0])[0] == "en"  # the setting wins
    monkeypatch.setattr(i18n, "os_languages", lambda *a, **k: ["ta-IN"])
    desktop._merge_app(lambda a: {k: v for k, v in a.items() if k != "language"})
    assert attrs(page(live, "/manage")[0])[0] == "en"  # a language with no table: English
