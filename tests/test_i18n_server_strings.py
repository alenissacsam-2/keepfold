"""Server-made strings the RC walkthrough (rows 12-14) found English in a hi or ml app.

Each one goes through `t` with the request's language; hi and ml (machine drafts) carry its key."""

import json

import pytest
from conftest import tiers

from keepfold import cli, doctor, i18n
from keepfold.app.status import facts
from keepfold.semantic import languages
from keepfold.vault import Vault

LANGS = ("hi", "ml")


def _table(lang):
    return json.loads((i18n.DIR / f"{lang}.json").read_text(encoding="utf-8"))


@pytest.fixture(params=LANGS)
def lang(request, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", request.param)
    return request.param


# ---- row 12: the restore-test line on Settings, Dashboard and notes folder ----


def test_restore_line_is_worded(lang, root_plain):
    english = doctor.restore_test({})[2]
    assert english in _table(lang)
    assert facts.vault(root_plain)["restore_test"][1] == _table(lang)[english]


# ---- row 13: Settings, Setup ----

PRODUCT_NAMES = {"Claude (claude.ai)", "ChatGPT", "Gemini", "Perplexity"}  # stay as they are


def test_setup_strings_have_a_key_in_every_language():
    from keepfold import chats, importers
    from keepfold.app import wizard
    from keepfold.semantic import presets

    names = {g["name"] for g in {**chats.GUIDES, **importers.GUIDES}.values()} - PRODUCT_NAMES
    sizes = {wizard.EMBED["size"], wizard.GIT_SIZE, *(s for s, _ in wizard._OLLAMA_SIZES.values())}
    presets_ = {p[k] for p in presets.PRESETS.values() for k in ("size", "ram", "languages")}
    for code in LANGS:
        missing = (names | sizes | presets_ | set(languages.NAMES.values())) - set(_table(code))
        assert not missing, (code, sorted(missing))


def test_language_chips_and_sizes_are_worded(lang):
    from keepfold.app import wizard

    t = _table(lang)
    assert {c["code"]: c["name"] for c in languages.offered()}["hi"] == t["Hindi"]
    assert languages.pick(["hi", "as", "or"], 16)["unmeasured"] == [t["Assamese"], t["Odia"]]
    assert wizard._plan(None, "x", wizard.GIT_SIZE, "p")["size"] == t[wizard.GIT_SIZE]


# ---- row 14: Wrap-up, the interview's saved line ----


def test_interview_saved_line_is_worded(lang, tmp_path, home):
    from keepfold import interview

    root = tmp_path / "Keepfold"
    cli._init(root, default=True, layout="legacy")
    interview.record(Vault(root), "work", "B.Tech biotech", "2026-12-30")
    english = "Studies or works on:"
    assert english in _table(lang)
    assert f"{_table(lang)[english]} B.Tech biotech" in tiers(root)


def test_language_chips_name_each_language_in_its_own_script(lang):
    own = {"en": "English", "hi": "हिन्दी", "ml": "മലയാളം", "bn": "বাংলা", "ta": "தமிழ்"}
    shown = {c["code"]: c["name"] for c in languages.offered()}
    assert {k: shown[k] for k in own} == own
