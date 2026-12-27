"""The command line's own lines, in Hindi and Malayalam: every text of `cli/messages.py` is in
the source and in both language files, `i18n.same` falls back to English, and the language setting
switches a CLI error, a fixed line and a doctor row. MCP text stays English."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import i18n
from keepfold.cli import app, health
from keepfold.cli import messages as cli_messages

SRC = Path(i18n.__file__).parent
LANGS = SRC / "assets" / "i18n"
TEXTS = cli_messages.I18N_KEYS


def table(code: str) -> dict:
    return json.loads((LANGS / f"{code}.json").read_text(encoding="utf-8"))


def source_strings() -> set[str]:
    out: set[str] = set()
    for path in SRC.rglob("*.py"):
        if path.name == "messages.py" and path.parent.name == "cli":
            continue
        out.update(
            n.value
            for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        )
    return out


def test_the_catalog_has_about_three_hundred_texts():
    assert 250 <= len(TEXTS) == len(set(TEXTS)) <= 320


def test_every_catalog_text_is_in_the_source_exactly():
    known = source_strings()
    assert [t for t in TEXTS if t not in known] == []


@pytest.mark.parametrize("code", ["hi", "ml"])
def test_every_text_has_a_translation_in_each_language(code):
    t = table(code)
    assert [k for k in TEXTS if not isinstance(t.get(k), str) or not t[k].strip()] == []
    assert t["@meta"]["status"] == "machine draft"  # said in the file, as the web strings do


def test_hindi_and_malayalam_hold_the_same_keys():
    assert set(table("hi")) == set(table("ml"))


@pytest.mark.parametrize("code", ["hi", "ml"])
def test_a_translation_keeps_the_commands_and_flags_of_its_english(code):
    t = table(code)
    for en in TEXTS:
        for word in en.replace("`", " ").split():
            if word.startswith("--") and word[2:3].isalpha():
                assert word.strip(".,;:()") in t[en], (en, word)


def test_same_gives_the_language_entry_or_english(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    assert i18n.same("No playbooks.") == table("hi")["No playbooks."] != "No playbooks."
    assert i18n.same("a text no language has") == "a text no language has"
    # data is never formatted: braces stay as they came
    assert i18n.same("id {0,80} {x.y}") == "id {0,80} {x.y}"
    monkeypatch.setenv("KEEPFOLD_LANG", "ml")
    assert i18n.same("No playbooks.") == table("ml")["No playbooks."]
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    assert i18n.same("No playbooks.") == "No playbooks."


def test_a_language_without_a_file_shows_english(monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "xx")  # not a language: the OS's, which is English in tests
    monkeypatch.setattr(i18n, "detect", lambda *a, **k: "en")
    assert i18n.same("No playbooks.") == "No playbooks."


def cli_error() -> str:
    r = CliRunner().invoke(app, ["browse", "import"])  # no vault anywhere
    assert r.exit_code == 1
    return r.output


def test_the_language_setting_switches_a_cli_error(monkeypatch):
    english = "error (invalid_argument): No vault set;"
    assert cli_error().startswith(english)
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    hindi = cli_error()
    assert hindi.startswith("त्रुटि (invalid_argument): कोई नोट्स फ़ोल्डर तय नहीं है;")
    monkeypatch.setenv("KEEPFOLD_LANG", "ml")
    assert cli_error().startswith("പിശക് (invalid_argument): നോട്ട്സ് ഫോൾഡർ സജ്ജമാക്കിയിട്ടില്ല;")


def test_a_fixed_cli_line_follows_the_language(root, monkeypatch):
    def said() -> str:
        r = CliRunner().invoke(app, ["session", "close", "--vault", str(root)])
        return r.output.strip()

    assert said() == "No orphan sessions to close."
    monkeypatch.setenv("KEEPFOLD_LANG", "ml")
    assert said() == table("ml")["No orphan sessions to close."]


def test_a_doctor_row_is_worded_and_its_status_stays_machine_readable(monkeypatch, capsys):
    monkeypatch.setattr(
        health,
        "doctor_results",
        lambda *a, **k: [
            ("WARN", "Backup encryption", "something 12 wide", "Run `keepfold backup setup`.")
        ],
    )
    monkeypatch.setattr("keepfold.doctor.connects", list)
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    health._print_checks(None, False)
    out = capsys.readouterr().out
    assert out.startswith("WARN  बैकअप एन्क्रिप्शन: something 12 wide")  # a detail with data stays
    assert "ठीक करें: बैकअप के लिए `keepfold backup setup` चलाएँ।" in out
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    health._print_checks(None, False)
    assert (
        "WARN  Backup encryption: something 12 wide\n      fix: Run `keepfold backup setup`."
        in (capsys.readouterr().out)
    )


def test_the_error_an_ai_app_reads_stays_english(monkeypatch):
    from keepfold.vault import VaultError

    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    assert str(VaultError("busy", "No open Keepfold session to close.")) == (
        "No open Keepfold session to close."
    )


def test_the_second_hundred_and_fifty_lines_follow_the_language(root, monkeypatch):
    """P3-084: another fixed line and a VaultError text the command line words (the error an AI
    app reads stays English, as above)."""

    def said(*args) -> str:
        return CliRunner().invoke(app, [*args, "--vault", str(root)]).output.strip()

    for code in ("hi", "ml"):
        monkeypatch.setenv("KEEPFOLD_LANG", code)
        assert said("trust", "list") == table(code)["No AI app has called Keepfold yet."]
        # `--dry-run` with no `--auto`: the VaultError's text, worded by cli_command
        out = said("import-chats", "--dry-run")
        assert table(code)["--dry-run goes with --auto."] in out, out
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    assert said("trust", "list") == "No AI app has called Keepfold yet."
