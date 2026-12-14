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
        (d / f"{code}.json").write_text(json.dumps({"@meta": meta, **(HI if code == "hi" else {})}, ensure_ascii=False), encoding="utf-8")
    (d / "keys.json").write_text(json.dumps({k: {"where": ["app"]} for k in HI}), encoding="utf-8")
    monkeypatch.setattr(i18n, "DIR", d)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_picking_a_language_reloads_in_it_and_same_as_this_computer_clears_the_choice(tmp_path, url, langs):
    status = {"rows": [], "first_run": False, "update": None, "whats_new": {"show": [], "current": None}, "land": "status"}
    init = [STUB, f"window.__stub['/api/status'] = {json.dumps(status)}; 0"]
    out = run_page(tmp_path, url + "#status", [
        READY, until("!!document.querySelector('#language')", 8000), click("#language"),
        until("document.querySelectorAll('.select-item').length >= 3"),
        ev("[...document.querySelectorAll('.select-item')].map((o) => [o.getAttribute('lang'), o.textContent])"),
        click(".select-item[lang=hi]"),
        until("document.documentElement.lang === 'hi' && !!document.querySelector('#computer')?.textContent.includes('यह कंप्यूटर')", 20000),
        ev("[document.documentElement.lang, !!document.querySelector('#computer')?.textContent.includes('यह कंप्यूटर')]"),
    ], init=init)
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    assert out["vals"][2] is True and out["vals"][4] is True  # the waits held
    opts, hi = out["vals"][3], out["vals"][5]
    assert opts[0][0] in (None, "") and opts[0][1].startswith("Same as")
    by = {c: t for c, t in opts if c}
    assert by["en"] == "English" and "machine draft" in by["hi"] and "Hindi" in by["hi"]
    assert hi[0] == "hi" and hi[1] is True
    assert desktop._app_cfg().get("language") == "hi"
    run_page(tmp_path, url + "#status", [
        READY, until("!!document.querySelector('#language')", 8000), click("#language"),
        until("document.querySelectorAll('.select-item').length >= 3"),
        click(".select-item:not([lang])"), until("document.documentElement.lang === 'en'", 15000),
    ], init=init)
    assert "language" not in desktop._app_cfg()
