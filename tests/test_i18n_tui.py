"""The terminal shell's strings: every id has a Hindi and a Malayalam entry, the `{name}` slots
match the English, and `say()` picks the current language and falls back to English.

The catalogues live in assets/i18n/tui/<code>.json, flat (id -> text) with an `@meta` block like
the other language files. They sit in their own folder because the app's catalogue rules key
every entry by its English sentence, which the shell's short ids are not."""

from __future__ import annotations

import json
import re

import pytest

from keepfold import i18n
from keepfold.tui import messages
from keepfold.tui.messages import STRINGS, say

REAL = i18n.DIR / "tui"
SLOT = re.compile(r"\{([A-Za-z]+)\}")
LANGS = ("hi", "ml")


@pytest.fixture(autouse=True)
def fresh_language():
    """`say` reads the language once per process; each test sets its own, so read it again."""
    messages.reset_language()
    messages._table.cache_clear()
    yield
    messages.reset_language()
    messages._table.cache_clear()


def load(code: str) -> dict:
    return json.loads((REAL / f"{code}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("code", LANGS)
def test_every_string_id_has_an_entry(code):
    table = load(code)
    entries = {k: v for k, v in table.items() if k != "@meta"}
    assert set(entries) == set(STRINGS), (
        sorted(set(STRINGS) - set(entries)),
        sorted(set(entries) - set(STRINGS)),
    )
    assert all(isinstance(v, str) and v.strip() for v in entries.values())


@pytest.mark.parametrize("code", LANGS)
def test_slots_match_the_english_exactly(code):
    table = load(code)
    bad = [
        k for k, en in STRINGS.items() if sorted(SLOT.findall(table[k])) != sorted(SLOT.findall(en))
    ]
    assert bad == []


@pytest.mark.parametrize("code", LANGS)
def test_meta_marks_a_machine_draft(code):
    meta = load(code)["@meta"]
    assert meta["code"] == code
    assert meta["status"] == "machine draft"
    assert meta["coverage"] == "full"
    assert meta["dir"] == "ltr" and meta["script"] == "indic"


@pytest.fixture
def lang_dir(tmp_path, monkeypatch):
    """A copy of the language dir (hi.json is what makes `hi` a language), with tui/ empty."""
    (tmp_path / "tui").mkdir()
    (tmp_path / "hi.json").write_text(
        (i18n.DIR / "hi.json").read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(i18n, "DIR", tmp_path)
    return tmp_path


@pytest.fixture
def language(monkeypatch):
    """Set the language the way the other i18n tests do: the env var, no config file."""

    def set_to(code: str) -> None:
        monkeypatch.setenv("KEEPFOLD_LANG", code)

    return set_to


def test_say_returns_hindi_when_the_language_is_hi(language):
    language("hi")
    assert say("home.morning") == load("hi")["home.morning"]
    assert say("ago.min", n=3) == load("hi")["ago.min"].format(n=3)


def test_say_returns_malayalam_when_the_language_is_ml(language):
    language("ml")
    assert say("cmd.quit") == load("ml")["cmd.quit"]


def test_say_is_english_for_en(language):
    language("en")
    assert say("home.morning") == STRINGS["home.morning"]


def test_missing_id_falls_back_to_english(language, lang_dir):
    (lang_dir / "tui" / "hi.json").write_text(
        json.dumps({"home.morning": "सुप्रभात।"}, ensure_ascii=False), encoding="utf-8"
    )
    language("hi")
    assert say("home.morning") == "सुप्रभात।"
    assert say("home.evening") == STRINGS["home.evening"]


def test_a_translation_that_drops_a_slot_is_rejected(language, lang_dir):
    (lang_dir / "tui" / "hi.json").write_text(
        json.dumps({"ago.min": "कुछ मिनट पहले", "ago.hour": "{n} घंटे पहले {x}"}, ensure_ascii=False),
        encoding="utf-8",
    )
    language("hi")
    assert say("ago.min", n=3) == "3 min ago"
    assert say("ago.hour", n=2) == STRINGS["ago.hour"].format(n=2)


def test_a_broken_catalogue_falls_back_to_english(language, lang_dir):
    (lang_dir / "tui" / "hi.json").write_text("{not json", encoding="utf-8")
    language("hi")
    assert say("home.morning") == STRINGS["home.morning"]


def test_english_strings_still_format_with_values():
    assert say("cmd.unknown", name="/x") == "Unknown command /x"


def test_say_survives_the_language_being_cleared_between_its_check_and_its_read(
    language, monkeypatch
):
    """Settings clears the cached language on a worker thread while the draw loop calls say():
    a list that claims to be filled and then is empty must read the language again, not raise."""

    class Cleared(list):
        def __bool__(self):
            return True  # what an `if not _lang` check saw just before the clear

    language("hi")
    monkeypatch.setattr(messages, "_lang", Cleared())
    assert say("home.morning") == load("hi")["home.morning"]


def test_page_titles_follow_the_language(language):
    """The tabs, the palette and the title row name a page in the app language (hi/ml drafts)."""
    from keepfold.tui.pages import PAGES

    language("en")
    assert [p.title() for p in PAGES.values()] == [
        "Home",
        "Today",
        "Search",
        "Brain",
        "Hub",
        "Settings",
    ]
    language("hi")
    messages.reset_language()
    assert PAGES["home"].title() == load("hi")["tab.home"] != "Home"
    language("ml")
    messages.reset_language()
    assert PAGES["settings"].title() == load("ml")["tab.settings"] != "Settings"


def test_the_intro_boot_log_follows_the_language(language):
    from keepfold.tui import intro_text

    language("en")
    assert intro_text.label("vault") == "vault"
    assert (
        intro_text.detail("model", "skipped", "not_downloaded")
        == "words only; add meanings in /setup"
    )
    assert intro_text.detail("home", "ok", "1200") == "1,200 pages"
    language("hi")
    messages.reset_language()
    assert intro_text.label("vault") == load("hi")["intro.label.vault"]
    assert intro_text.tagline() == load("hi")["intro.tagline"]
    assert intro_text.detail("home", "ok", "1200") == "1,200 पेज"
