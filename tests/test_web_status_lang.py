# ruff: noqa: E501, F811
"""The Language row on Status. A temp language dir holds a fully covered fake `hi`; picking it
reloads the page in Hindi, and "Same as..." clears `app.language`."""

from __future__ import annotations

import json

import pytest
from _web_shell_helpers import READY, STUB, click, ev, live, run_page, until, url  # noqa: F401  (url and live are fixtures)
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)

from keepfold import i18n
from keepfold.app import desktop

pytestmark = pytest.mark.usefixtures("home", "fakes")
HI = {
    "Look": "रूप",
    "Language": "भाषा",
}


@pytest.fixture
def langs(tmp_path, monkeypatch):
    d = tmp_path / "i18n"
    d.mkdir()
    for code in ("en", "hi", "ml"):
        meta = json.loads((i18n.DIR / f"{code}.json").read_text(encoding="utf-8"))["@meta"]
        meta["coverage"] = "full"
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
        url + "#settings/appearance",
        [
            READY,
            until("!!document.querySelector('#language')", 8000),
            click("#language"),
            until("document.querySelectorAll('.k-pop-item').length >= 3"),
            ev(
                "[[...document.querySelectorAll('.k-pop-item')].map((o) => [o.getAttribute('lang'), o.textContent]), document.querySelector('#language-field')?.textContent]"
            ),
            click(".k-pop-item[lang=hi]"),
            until(
                "document.documentElement.lang === 'hi' && !!document.querySelector('#appearance')?.textContent.includes('रूप')",
                20000,
            ),
            ev(
                "[document.documentElement.lang, !!document.querySelector('#appearance')?.textContent.includes('रूप')]"
            ),
        ],
        init=init,
    )
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    assert out["vals"][2] is True and out["vals"][4] is True  # the waits held
    (opts, row), hi = out["vals"][3], out["vals"][5]
    assert opts[0][0] in (None, "") and opts[0][1].startswith("Same as")
    by = {c: t for c, t in opts if c}
    assert by["en"] == "English" and by["hi"] == "हिन्दी \u00b7 Hindi"
    assert by["ml"] == "മലയാളം \u00b7 Malayalam"  # no "machine draft" inside a name
    assert "Hindi and Malayalam screens are machine drafts. Corrections welcome." in row
    assert hi[0] == "hi" and hi[1] is True
    assert desktop._app_cfg().get("language") == "hi"
    run_page(
        tmp_path,
        url + "#settings/appearance",
        [
            READY,
            until("!!document.querySelector('#language')", 8000),
            click("#language"),
            until("document.querySelectorAll('.k-pop-item').length >= 3"),
            click(".k-pop-item:not([lang])"),
            until("document.documentElement.lang === 'en'", 15000),
        ],
        init=init,
    )
    assert "language" not in desktop._app_cfg()


# ---- done bar 5 and 6: the real Hindi table, end to end ----

NAV_TITLES = [
    "Home",
    "Brain",
    "Chat",
    "Needs you",
    "Wrap-up",
    "Vault & Settings",
]  # the sidebar's places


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
        url + "#settings/appearance",
        [
            READY,
            until("!!document.querySelector('#language')", 8000),
            click("#language"),
            until("document.querySelectorAll('.k-pop-item').length >= 3"),
            click(".k-pop-item[lang=hi]"),
            until(
                "document.documentElement.lang === 'hi' && !!document.querySelector('.ks-side')",
                20000,
            ),
            {
                "op": "until",
                "js": "!!document.querySelector('main h1')",
                "ms": 8000,
                "skip": True,
            },  # the page head draws after the 300 ms skeleton handoff
            until("document.fonts.status === 'loaded'", 8000),
            ev(
                "[document.documentElement.lang, document.documentElement.dataset.script, document.documentElement.dir, document.querySelector('.ks-side').textContent, document.querySelector('main h1').textContent, "
                + face
                + "]"
            ),
            {"op": "goto", "url": url.split("/manage")[0] + "/?t=" + live.token},
            until("!!document.querySelector(\"a.ks-item[href='#home']\")", 20000),
            until("document.fonts.status === 'loaded'", 8000),
            ev(
                "[document.documentElement.lang, document.documentElement.dataset.script, [...document.querySelectorAll('.ks-nav .ks-item-label')].map((e) => e.textContent), "
                + face
                + "]"
            ),
        ],
        init=init,
    )
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    lang, script, direction, rail, h1, faces = out["vals"][5]
    assert (lang, script, direction) == ("hi", "indic", "ltr")
    assert all(hi[s] in rail for s in NAV_TITLES), [
        s for s in NAV_TITLES if hi[s] not in rail
    ]  # the sidebar reads from the table
    assert (
        h1 == hi["Appearance & sound"] and "loaded" in faces
    )  # a heading from the table; Anek Devanagari is in use
    dlang, dscript, labels, dfaces = out["vals"][8]
    assert (dlang, dscript) == ("hi", "indic") and "loaded" in dfaces
    assert labels[:2] == [hi["Home"], hi["Brain"]] and set(labels) <= {
        hi[k] for k in [*NAV_TITLES, "Study"]
    }, labels  # the places read from the table (Study is for students only)
    assert desktop._app_cfg().get("language") == "hi"
    run_page(
        tmp_path,
        url + "#settings/appearance",
        [
            READY,
            until("!!document.querySelector('#language')", 8000),
            click("#language"),
            until("document.querySelectorAll('.k-pop-item').length >= 3"),
            click(".k-pop-item:not([lang])"),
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
