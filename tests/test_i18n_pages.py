# ruff: noqa: F811  (the imported `live` fixture is a parameter below)
"""G19 S1: the served pages carry the language (html lang, dir, data-script, the `#strings`
block), `/api/app/language` reads and writes `app.language`, and a snapshot in Hindi inlines
the Devanagari face. A temp language dir stands in for the real files."""

from __future__ import annotations

import html
import json
import re

import pytest
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_dashboard import _dash_parts, _fonts_in
from test_web_skeleton import live  # noqa: F401  (a fixture)

from keepfold import dashboard, i18n
from keepfold.app import desktop, server

pytestmark = pytest.mark.usefixtures("home", "fakes")

EVIL = "Danger </script><!-- https://x.test"
KEYS = {
    "App only": {"where": ["app"]},
    "Dash only": {"where": ["dash"]},
    "Capture only": {"where": ["capture"]},
    "App and dash": {"where": ["app", "dash"]},
    EVIL: {"where": ["app", "dash", "capture"]},
}
HI = {
    "App only": "ऐप",
    "Dash only": "डैश",
    "Capture only": "कैप्चर",
    "App and dash": "दोनों",
    EVIL: "ख़तरा </script><!-- ://",
}
BLOCK = re.compile(r'<script type="application/json" id="strings">(.*?)</script>', re.DOTALL)


@pytest.fixture
def langs(tmp_path, monkeypatch):
    """A language dir with a fully covered `hi`, a partial `ml` and the fake keys."""
    d = tmp_path / "i18n"
    d.mkdir()
    for code in ("en", "hi", "ml"):
        meta = json.loads((i18n.DIR / f"{code}.json").read_text(encoding="utf-8"))["@meta"]
        meta["coverage"] = "full" if code != "ml" else "partial"
        (d / f"{code}.json").write_text(
            json.dumps({"@meta": meta, **(HI if code == "hi" else {})}, ensure_ascii=False),
            encoding="utf-8",
        )
    (d / "keys.json").write_text(json.dumps(KEYS), encoding="utf-8")
    monkeypatch.setattr(i18n, "DIR", d)
    return d


def page(app, path, lang="en"):
    st, _, raw, r = call(app, "GET", f"{path}?t={app.token}", token=False)
    assert st == 200 and b"{{" not in raw
    text = raw.decode()
    return text, json.loads(BLOCK.search(text)[1]), r


def attrs(text):
    return re.search(r'<html lang="([^"]*)" dir="([^"]*)" data-script="([^"]*)">', text).groups()


@pytest.mark.parametrize("path,where", [("/manage", "app"), ("/", "dash"), ("/capture", "capture")])
def test_each_page_carries_its_language_and_only_its_keys(live, langs, monkeypatch, path, where):
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    text, table, r = page(live, path)
    assert attrs(text) == ("hi", "ltr", "indic")
    want = {k for k, v in KEYS.items() if where in v["where"]}
    assert set(table) == {"@meta", *want} and table["@meta"]["code"] == "hi"
    assert all(table[k] == HI[k] for k in want)
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    text, table, _ = page(live, path)
    assert attrs(text) == ("en", "ltr", "latin") and set(table) == {"@meta"}


def test_a_value_cannot_end_the_block_and_the_csp_is_unchanged(live, langs, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    for path in ("/", "/manage", "/capture"):
        text, table, r = page(live, path)
        block = BLOCK.search(text)[1]
        assert "<" not in block and "://" not in block.replace(":\\/\\/", "")
        assert table[EVIL] == HI[EVIL]  # the escape reads back as the same text
        assert text.count("</script>") == text.count("<script")  # one end tag per element
        assert r.getheader("Content-Security-Policy") == server.CSP
    assert "unsafe-inline" not in server.CSP and "script-src" not in server.CSP


def test_the_reopen_line_the_banner_and_the_expired_page_go_through_t(live, langs, monkeypatch):
    english = {"reopen": server.reopen(), "banner": server.READ_ONLY["too_new"]}
    d = langs / "hi.json"
    data = json.loads(d.read_text(encoding="utf-8"))
    data[english["reopen"]] = "फिर खोलें &\"'"
    data[english["banner"]] = "केवल पढ़ने के लिए <b>"
    data["This link has no valid key. Open the link that {cmd} printed, or run it again."] = (
        "कोई वैध कुंजी नहीं {cmd}"
    )
    data["This link has no valid key. Open Keepfold from the Start menu again."] = "कोई कुंजी नहीं"
    d.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    monkeypatch.setattr(type(live), "read_only", lambda self: english["banner"])
    text, _, _ = page(live, "/manage")
    assert f'data-reopen="{html.escape('फिर खोलें &"' + chr(39))}"' in text
    assert '<p class="readonly" role="status">केवल पढ़ने के लिए &lt;b&gt;</p>' in text
    # the 401 page for a link without a key (the gate sends it; `/` itself is served keyless)
    assert "कोई कुंजी नहीं" in server.expired(True).decode()
    assert "कोई वैध कुंजी नहीं <code>keepfold app</code>" in server.expired(False).decode()
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    assert english["reopen"] in page(live, "/manage")[0]


def test_language_get_lists_what_can_be_chosen(live, langs, monkeypatch):
    monkeypatch.delenv("KEEPFOLD_LANG")  # conftest pins en; here the OS decides
    monkeypatch.setattr(i18n, "os_languages", lambda *a, **k: ["hi-IN"])
    st, got, _, _ = call(live, "GET", "/api/app/language")
    assert st == 200 and got["language"] == "hi" and got["chosen"] is False
    assert got["detected"] == "hi"
    assert [row["code"] for row in got["languages"]] == ["en", "hi"]  # ml is partial
    assert set(got["languages"][1]) == {"code", "name", "english", "status"}
    assert got["languages"][1]["name"] == "हिन्दी"
    assert call(live, "GET", "/api/app/language", token=False)[0] == 401


def test_language_post_validates_writes_and_clears(live, langs, monkeypatch):
    monkeypatch.setattr(i18n, "os_languages", lambda *a, **k: [])
    assert call(live, "POST", "/api/app/language", {"language": "hi"}, token=False)[0] == 401
    st, got, _, _ = call(live, "POST", "/api/app/language", {"language": "hi"})
    assert st == 200 and got["language"] == "hi" and got["chosen"] is True
    assert desktop._app_cfg()["language"] == "hi"
    assert attrs(page(live, "/manage")[0])[0] == "hi"  # no env needed: the setting decides
    for bad in (
        {"language": "xx"},
        {"language": "ml"},
        {"language": "../hi"},
        {"language": 5},
        {"language": "keys"},
        {},
        {"language": "hi", "x": 1},
    ):
        st, got, _, _ = call(live, "POST", "/api/app/language", bad)
        assert st == 400 and "error" in got and desktop._app_cfg()["language"] == "hi", bad
    st, got, _, _ = call(live, "POST", "/api/app/language", {"language": None})
    assert st == 200 and got["language"] == "en" and got["chosen"] is False
    assert "language" not in desktop._app_cfg()


def test_language_post_keeps_the_other_app_settings_and_relabels_the_tray(live, langs):
    desktop._merge_app(lambda a: {**a, "hotkey": "Ctrl+Alt+K"})
    seen = []
    live.desktop = type("D", (), {"refresh_tray": lambda self: seen.append(1)})()
    call(live, "POST", "/api/app/language", {"language": "hi"})
    cfg = desktop._app_cfg()
    assert seen == [1] and (cfg["hotkey"], cfg["language"]) == ("Ctrl+Alt+K", "hi")
    live.desktop = type("D", (), {"refresh_tray": lambda self: 1 / 0})()  # a tray failure
    assert call(live, "POST", "/api/app/language", {"language": None})[0] == 200
    live.desktop = object()  # no hook yet (S2 not merged): fine
    assert call(live, "POST", "/api/app/language", {"language": "hi"})[0] == 200
    live.desktop = None


def faces(snapshot):
    return " ".join(_fonts_in(_dash_parts(snapshot)[2]))


def test_a_hindi_snapshot_inlines_devanagari_for_an_english_blob(langs, monkeypatch):
    blob = {"pages": [{"title": "Plain English"}]}
    english = dashboard.render_dash_snapshot(blob)
    assert attrs(english) == ("en", "ltr", "latin") and "Anek Devanagari" not in faces(english)
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    hindi = dashboard.render_dash_snapshot(blob)
    assert attrs(hindi) == ("hi", "ltr", "indic") and "{{" not in hindi
    assert "Anek Devanagari|data" in faces(hindi)
    table = json.loads(BLOCK.search(hindi)[1])
    assert set(table) == {"@meta", "Dash only", "App and dash", EVIL}  # dash keys only
    assert (
        hindi.count('id="strings"') == 1
        and json.loads(re.search(r'id="data">(.*?)</script>', hindi, re.DOTALL)[1]) == blob
    )
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    assert dashboard.render_dash_snapshot(blob) == english  # nothing sticks between renders
