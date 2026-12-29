"""slice the app's Python strings go through keepfold.i18n at the moment they are shown.

A tiny `hi` table in a temp language dir stands in for the real one (those entries arrive with
the translation slices); with `en` every text is byte-identical to the English source. The
literal check at the end is the Python half of the plan's done bar (item 2)."""

from __future__ import annotations

import ast
import json
import sys
import threading
import types
from datetime import UTC, datetime
from pathlib import Path

import pytest

from keepfold import fde, i18n
from keepfold.app import actions, desktop, status, wizard
from keepfold.app.routes import setup as setup_routes

MARK = "\u00abhi\u00bb "
META = {
    "code": "hi",
    "name": "Hindi",
    "english": "Hindi",
    "locale": "hi-IN",
    "dir": "ltr",
    "script": "indic",
    "status": "machine draft",
    "coverage": "partial",
    "plural_one": [0, 1],
    "reviewed": [],
}
KEYS = [
    "Open Keepfold",
    "Quick capture",
    "Quick capture ({key})",
    "Recent saves",
    "Quit",
    "Start with Windows",
    "{job} finished",
    "{job} failed",
    "Weekly backup",
    "{count} to confirm",
    "{name} test in {days} days",
    "{name} test tomorrow",
    "Notes folder",
    "Search model",
    "AI apps",
    "Change folder",
    "Open",
    "Set up",
    "not set",
    "not downloaded",
    "none connected",
    "Git",
    "off in settings",
    "Your choice: Keepfold keeps no history of your notes folder, so undo is off.",
    "never imported",
    "Fast",
    "Best for meaning",
    "Without it, search matches words only.",
    "about 2 GB",
    "Fast on any computer; good enough to sort pages into topics.",
    "{gb} GB of graphics memory (NVIDIA)",
    "memory size unknown",
    "about 65 MB",
    "about 0.5 GB",
    "English",
    "Setup \u2192 Connect AI apps.",
    "Backup",
    "Download",
    "{name} is building its index.",
    "downloaded, {name} in use",
    "Finds notes by meaning, not just matching words.",
    wizard.TEMP_REFUSED,
    "Ready. Search now uses {name}.",
    status.TEMP_VAULT,
]
PLURALS = [
    ("{n} review due today", "{n} reviews due today"),
    ("{count} chat filed", "{count} chats filed"),
    ("{count} thing found about you", "{count} things found about you"),
    ("{n} chat page moved to {folder} on {day}", "{n} chat pages moved to {folder} on {day}"),
]


def hi(text: str) -> str:
    return MARK + text


@pytest.fixture
def hindi(tmp_path, monkeypatch):
    lang = tmp_path / "lang"
    lang.mkdir()
    table: dict = {"@meta": META}
    table.update({k: hi(k) for k in KEYS})
    table.update(
        {f"{one} | {other}": {"one": hi(one), "other": hi(other)} for one, other in PLURALS}
    )
    (lang / "hi.json").write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(i18n, "DIR", lang)
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")  # conftest's autouse fixture sets en
    return lang


@pytest.fixture
def vault(root_plain):
    (root_plain / ".keepfold").mkdir(exist_ok=True)
    return root_plain


class Item:
    def __init__(self, text, action=None, **kw):
        self.text, self.action = text, action


class Menu(list):
    SEPARATOR = object()

    def __init__(self, *items):
        super().__init__(i for i in items if isinstance(i, Item))


class Icon:
    def __init__(self, name, image, title, menu):
        self.menu, self.updates = menu, 0

    def run(self):
        pass

    run_detached = run

    def update_menu(self):
        self.updates += 1


def texts(menu) -> list[str]:
    return [i.text(i) if callable(i.text) else i.text for i in menu]


@pytest.fixture
def tray(monkeypatch):
    mod = types.ModuleType("pystray")
    mod.Icon, mod.Menu, mod.MenuItem = Icon, Menu, Item
    monkeypatch.setitem(sys.modules, "pystray", mod)
    monkeypatch.setattr(sys, "platform", "win32")
    return desktop.Desktop(types.SimpleNamespace(), "http://x")


EN_TRAY = ["Open Keepfold", "Quick capture", "Recent saves", "Start with Windows", "Quit"]


def test_tray_items_follow_the_language_and_relabel_on_update(tray, hindi, monkeypatch):
    icon = desktop._tray(tray)
    assert texts(icon.menu) == [hi(x) for x in EN_TRAY]
    monkeypatch.setenv("KEEPFOLD_LANG", "en")  # the same items, drawn again after a switch
    assert texts(icon.menu) == EN_TRAY


def test_the_capture_label_names_the_key_in_either_language(hindi, monkeypatch):
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    d.hotkey = types.SimpleNamespace(label=lambda: "Ctrl+Alt+Space")
    assert d.capture_label() == hi("Quick capture (Ctrl+Alt+Space)")
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    assert d.capture_label() == "Quick capture (Ctrl+Alt+Space)"


def test_refresh_tray_is_the_hook_and_a_no_op_without_a_tray(tray):
    tray.tray = None
    tray.refresh_tray()
    tray.tray = Icon("k", None, "k", Menu())
    tray.refresh_tray()
    assert tray.tray.updates == 1


def test_the_window_menu_is_worded_when_built(tray, hindi):
    menu = types.SimpleNamespace(
        Menu=lambda title, items: [i for i in items if i is not None],
        MenuAction=lambda text, fn: text,
        MenuSeparator=lambda: None,
    )
    assert desktop._window_menu(tray, menu)[0] == [hi(x) for x in EN_TRAY]


def job(name, error=None, result=None):
    return types.SimpleNamespace(name=name, error=error, result=result, cancelled=threading.Event())


def test_job_notifications_are_worded_at_send_time(hindi, monkeypatch):
    sent: list[str] = []
    n = desktop.Notifier(None, sent.append)
    n.job_ended(job("Weekly backup"))
    n.job_ended(job("Weekly backup", error=OSError("x")))
    assert sent == [
        hi("{job} finished").replace("{job}", hi("Weekly backup")),
        hi("{job} failed").replace("{job}", hi("Weekly backup")),
    ]
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    sent.clear()
    n.job_ended(job("Weekly backup"))
    n.job_ended(job("Weekly backup", error=OSError("x")))
    assert sent == ["Weekly backup finished", "Weekly backup failed"]


LETTER = {
    "lines": [{"id": "filed", "n": 1}, {"id": "found", "n": 2000, "k": 3}, {"id": "other", "n": 9}]
}


def test_the_letter_note_matches_the_night_letter_in_english_and_is_worded_in_hindi(
    hindi, monkeypatch
):
    from keepfold.night import letter

    assert desktop._letter_note(LETTER) == hi("{count} chat filed").replace(
        "{count}", "1"
    ) + ", " + hi("{count} things found about you").replace("{count}", "2,000") + ", " + hi(
        "{count} to confirm"
    ).replace("{count}", "3")
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    assert desktop._letter_note(LETTER) == letter.note(LETTER)
    assert desktop._letter_note({"lines": []}) is None


NOON = datetime(2026, 11, 17, 12, tzinfo=UTC)  # the Acme test (vault_mini) is on 2026-11-20


def test_daily_notes_are_worded_at_send_time(vault, hindi, monkeypatch):
    from keepfold import planner
    from keepfold.levels import ConceptState

    states = {"two-pointers": ConceptState("two-pointers", state="needs_refresh")}
    monkeypatch.setattr(planner, "current_states", lambda *a, **k: (states, {}))
    got = [text for _, text in desktop.daily_notes(vault, NOON)]
    assert got == [
        hi("{n} review due today").replace("{n}", "1"),
        hi("{name} test in {days} days").replace("{name}", "Acme").replace("{days}", "3"),
    ]
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    assert [text for _, text in desktop.daily_notes(vault, NOON)] == [
        "1 review due today",
        "Acme test in 3 days",
    ]


def stub_slow_rows(monkeypatch):
    for fn in ("claude_code_row", "capture_row"):
        monkeypatch.setattr(status, fn, lambda *a, **k: None)
    for fn in ("llm_row", "history_row"):
        monkeypatch.setattr(status, fn, lambda *a, fn=fn, **k: {"id": fn[:-4]})
    for fn in ("pass_rows", "sync_rows"):
        monkeypatch.setattr(status, fn, lambda *a, **k: [])
    monkeypatch.setattr(status, "git_row", lambda: {"id": "git", "label": "Git"})
    monkeypatch.setattr(status, "moved_row", lambda root: {"value": "nothing to move"})
    # the disk row asks `kept` for the probe (slow=True) and reads .on; the other callers read a list
    monkeypatch.setattr(
        status,
        "kept",
        lambda key, fn, slow=False: fde.Status("on", "LUKS", "/") if key[0] == "fde" else [],
    )
    monkeypatch.setattr(
        status,
        "embedding",
        lambda root=None: {"downloaded": True, "active": "meaning", "pending": "fast"},
    )


def test_status_rows_are_worded_while_they_are_built(vault, hindi, monkeypatch):
    stub_slow_rows(monkeypatch)
    rows = {r["id"]: r for r in status.rows(vault)}
    assert rows["vault"]["label"] == hi("Notes folder")
    assert rows["embed"]["label"] == hi("Search model")
    assert rows["embed"]["value"] == hi("downloaded, {name} in use").replace(
        "{name}", hi("Best for meaning")
    )
    assert rows["embed"]["detail"] == (
        hi("Finds notes by meaning, not just matching words.")
        + " "
        + hi("{name} is building its index.").replace("{name}", hi("Fast"))
    )
    assert rows["apps"]["value"] == hi("none connected")
    assert rows["apps"]["action"] == {"go": "connect", "label": "Connect"}  # no entry: English


def test_status_rows_with_a_hindi_entry_for_the_action_label(vault, hindi, monkeypatch):
    stub_slow_rows(monkeypatch)
    monkeypatch.setattr(
        status,
        "embedding",
        lambda root=None: {"downloaded": False, "active": "fast", "pending": None},
    )
    row = next(r for r in status.rows(vault) if r["id"] == "embed")
    assert (row["value"], row["action"]) == (
        hi("not downloaded"),
        {"go": "setup", "label": hi("Download")},
    )
    assert row["detail"] == hi("Without it, search matches words only.")


def test_the_git_and_history_rows_are_worded(hindi, monkeypatch):
    from keepfold import session

    monkeypatch.setattr(session, "git_choice", lambda: (False, "off"))
    row = status.git_row()
    assert (row["label"], row["value"], row["action"]["label"]) == (
        hi("Git"),
        hi("off in settings"),
        hi("Open"),
    )
    assert row["detail"].startswith(MARK)
    assert status.history_row(None, {})["value"] == hi("never imported")


def test_archive_counts_use_the_plural_forms(hindi, monkeypatch):
    from keepfold import chat_archive

    for n, key in (
        (1, "{n} chat page moved to {folder} on {day}"),
        (2, "{n} chat pages moved to {folder} on {day}"),
    ):
        monkeypatch.setattr(
            chat_archive,
            "last_move",
            lambda v, n=n: {"count": n, "folder": "old", "day": "2026-11-01", "undo": "keepfold x"},
        )
        got = status.archive_row(Path("."))["value"]
        assert got == hi(key).replace("{n}", str(n)).replace("{folder}", "old").replace(
            "{day}", "2026-11-01"
        )


def test_the_status_row_values_that_are_data_are_not_translated(vault, hindi, monkeypatch):
    stub_slow_rows(monkeypatch)
    row = next(r for r in status.rows(vault) if r["id"] == "vault")
    assert row["value"] == str(vault) and isinstance(row["count"], int)


def test_the_model_catalogue_and_hardware_are_worded_when_served(hindi, monkeypatch):
    two = wizard.models()[0]
    assert (two["label"], two["bytes"], two["ollama"]) == ("Qwen 3.5 2B", 2 * 10**9, "qwen3.5:2b")
    assert two["size"] == hi("about 2 GB")
    assert two["tradeoff"] == hi("Fast on any computer; good enough to sort pages into topics.")
    assert wizard.MODELS[0]["tradeoff"].startswith("Fast")  # the source stays English
    assert wizard.hardware_label("8 GB of graphics memory (NVIDIA)") == hi(
        "{gb} GB of graphics memory (NVIDIA)"
    ).replace("{gb}", "8")
    assert wizard.hardware_label("memory size unknown") == hi("memory size unknown")
    assert wizard.hardware_label("8 GB of something new") == "8 GB of something new"
    monkeypatch.setattr(sys, "platform", "win32")
    assert wizard.temp_refused() == hi(wizard.TEMP_REFUSED)


def test_the_search_presets_are_worded_when_setup_serves_them(hindi):
    from keepfold import semantic

    fast = {
        "id": "fast",
        "name": "Fast",
        "size": "about 65 MB",
        "ram": "about 0.5 GB",
        "licence_url": "u",
    }
    got = setup_routes._preset_text([fast])[0]
    assert (got["size"], got["ram"], got["languages"]) == (
        hi("about 65 MB"),
        hi("about 0.5 GB"),
        hi("English"),
    )
    assert got["licence_url"] == "u"
    assert semantic.PRESETS["fast"]["size"] == "about 65 MB"  # the CLI's dict is untouched


def test_the_doctor_fix_hint_is_worded_when_served(hindi, monkeypatch):
    def doctor(job, vault=None):
        return ["WARN  AI app connected: none", "      fix: keepfold app"]

    monkeypatch.setattr("keepfold.cli.doctor", lambda *a, **k: None)
    monkeypatch.setattr(
        actions, "capture", lambda job, fn, vault=None: {"ok": True, "lines": doctor(None)}
    )
    got = actions.doctor(None, None)["lines"][1]
    assert got == "      fix: in this app, " + hi("Setup \u2192 Connect AI apps.")
    monkeypatch.setenv("KEEPFOLD_LANG", "en")
    assert actions.doctor(None, None)["lines"][1].endswith(
        "fix: in this app, Setup \u2192 Connect AI apps."
    )


def test_english_is_byte_identical(vault, monkeypatch):
    assert i18n.current() == "en"
    d = desktop.Desktop(types.SimpleNamespace(), "http://x")
    assert d.capture_label() == "Quick capture"
    assert wizard.models() == wizard.MODELS
    stub_slow_rows(monkeypatch)
    rows = {r["id"]: r for r in status.rows(vault)}
    assert rows["vault"]["label"] == "Notes folder"
    assert rows["apps"]["detail"] == "Without one, nothing reads or records anything."
    assert wizard.hardware_label("8 GB of graphics memory (NVIDIA)") == (
        "8 GB of graphics memory (NVIDIA)"
    )


# ---- the Python literal check (plan item 2) -------------------------------------------

SRC = Path(desktop.__file__).parent.parent
IN_SCOPE = [
    *(
        f"desktop/{m}.py"
        for m in ("settings", "os_hooks", "hotkeys", "notifier", "window", "tray", "entry")
    ),
    *(f"status/{p.name}" for p in sorted((SRC / "status").glob("*.py"))),
    "wizard.py",
    "hardware_probe.py",
    "restart_helper.py",
    "routes/setup.py",
    "actions.py",
]
FIELDS = {"label", "value", "detail", "note", "action", "tradeoff", "title", "text"}
WRAPS = {"t", "tn", "tc"}
SINKS = {"item", "MenuAction", "send", "notify", "_notify_mac", "_notify_linux"}  # tray, toasts

# (module, the start of the literal) -> why it is not a UI string
ALLOW = {
    ("wizard.py", "Qwen 3.5"): "a model's own name, not a sentence",
    ("wizard.py", "Fast on any computer"): "MODELS source text; wizard.models() words it",
    ("wizard.py", "Better one-line"): "MODELS source text; wizard.models() words it",
    ("wizard.py", "The best answers."): "MODELS source text; wizard.models() words it",
    (
        "hardware_probe.py",
        " GB of",
    ): "hardware() caches the English label; hardware_label() words it",
    ("hardware_probe.py", "memory size unknown"): "hardware() caches the English label (as above)",
}


def _name(f: ast.expr) -> str:
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _literals(n: ast.expr) -> list[str]:
    """The prose a field value can show: string constants reached through if/or/+ and the text
    parts of an f-string; a call (t, tn, tc, str, a helper) is not looked into."""
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return [n.value] if any(c.isalpha() for c in n.value) else []
    if isinstance(n, ast.JoinedStr):
        text = "".join(p.value for p in n.values if isinstance(p, ast.Constant))
        return [text] if any(c.isalpha() for c in text) else []
    if isinstance(n, ast.IfExp):
        return _literals(n.body) + _literals(n.orelse)
    if isinstance(n, ast.BoolOp):
        return [s for v in n.values for s in _literals(v)]
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        return _literals(n.left) + _literals(n.right)
    if isinstance(n, ast.Lambda):
        return _literals(n.body)
    return []


def untranslated() -> list[tuple[str, int, str]]:
    found = []
    for rel in IN_SCOPE:
        tree = ast.parse((SRC / rel).read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            vals: list[ast.expr] = []
            if isinstance(n, ast.Dict):
                vals += [
                    v
                    for k, v in zip(n.keys, n.values, strict=True)
                    if isinstance(k, ast.Constant) and k.value in FIELDS
                ]
            elif isinstance(n, ast.Call):
                vals += [k.value for k in n.keywords if k.arg in FIELDS]
                if _name(n.func) in SINKS:
                    vals += n.args[:1]
            for v in vals:
                found += [(rel, v.lineno, s) for s in _literals(v)]
    return [
        (rel, line, s)
        for rel, line, s in found
        if not any(rel == m and s.startswith(start) for (m, start) in ALLOW)
    ]


def test_no_ui_literal_is_left_in_the_in_scope_modules():
    left = untranslated()
    report = "\n".join(f"{rel}:{line}: {s[:70]!r}" for rel, line, s in left)
    assert not left, f"wrap these in t/tn/tc, or allow them with a reason:\n{report}"


def test_the_literal_check_sees_a_bare_literal(tmp_path, monkeypatch):
    (tmp_path / "x.py").write_text(
        'row = {"label": "Bare", "value": t("Wrapped"), "detail": f"Bare {n}", "id": "x"}\n'
        'send("Bare toast")\nitem(lambda _: "Bare item")\nf(note="a" if x else t("b"))\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys.modules[__name__], "SRC", tmp_path)
    monkeypatch.setattr(sys.modules[__name__], "IN_SCOPE", ["x.py"])
    assert [s for _, _, s in untranslated()] == ["Bare", "Bare ", "Bare toast", "Bare item", "a"]


def test_the_bug_report_stays_english_in_a_hindi_ui(vault, hindi, monkeypatch):
    from keepfold.app import diagnostics

    stub_slow_rows(monkeypatch)
    for fn in ("llm_row", "history_row", "git_row"):  # the report reads each row's state
        monkeypatch.setattr(
            status, fn, lambda *a, fn=fn, **k: {"id": fn[:-4], "label": fn, "state": "off"}
        )
    assert status.rows(vault)[0]["label"] == hi("Notes folder")  # the UI is in Hindi
    text = diagnostics.bundle(vault, logs=False)
    assert "Notes folder" in text and hi("Notes folder") not in text
    with i18n.english():
        assert i18n.current() == "en"
    assert i18n.current() == "hi"  # the override ends with the block


def test_the_hindi_backup_row_has_no_english_sentence_and_the_doctor_is_english(vault, monkeypatch):
    """The real hi table: the Backup row's value and next step are Hindi (the commands stay literal
    code in backticks); backup.stale(), which the CLI doctor prints, is unchanged English."""
    import re

    from keepfold import backup

    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    for age, encrypted in ((None, False), (None, True), (15, True)):
        monkeypatch.setattr(backup, "age_days", lambda *a, age=age, **k: age)
        monkeypatch.setattr(backup, "encrypted", lambda encrypted=encrypted: encrypted)
        row = status.backup_row(vault)
        for text in (row["value"], row["detail"]):
            assert re.search(r"[\u0900-\u097f]", text), text  # Hindi
            outside = re.sub(r"`[^`]*`", "", text)  # the commands stay literal code
            assert not re.search(r"[A-Za-z]{3,}", outside), text
        assert "`keepfold backup" in row["detail"]
        want = "never backed up" if age is None else "last backup 15 days ago"
        assert backup.stale(vault)[0] == want
