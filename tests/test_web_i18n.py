# ruff: noqa: E501
"""The web string runtime (`web/src/i18n.ts`) and the extractor (`web/scripts/strings.mjs`).

The runtime runs under node with type stripping against fake `#strings` blocks (react is stubbed, so no
node_modules is needed). The extractor runs on the fixture trees in tests/fixtures/i18n and needs
web/node_modules (vite's parser). Both skip without a new enough node."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "web" / "src" / "i18n.ts"
EXTRACTOR = ROOT / "web" / "scripts" / "strings.mjs"
FIX = ROOT / "tests" / "fixtures" / "i18n"
NODE = shutil.which("node")


def _node_ok() -> bool:
    if NODE is None:
        return False
    out = subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=30).stdout
    return int(out.lstrip("v").split(".")[0]) >= 22


needs_node = pytest.mark.skipif(not _node_ok(), reason="needs node 22+")
needs_vite = pytest.mark.skipif(
    not (ROOT / "web" / "node_modules" / "vite").is_dir(), reason="needs web/node_modules"
)


def _run_runtime() -> dict:
    cmd = [
        NODE,
        "--experimental-strip-types",
        "--no-warnings",
        "--import",
        (ROOT / "tests" / "i18n_hooks.mjs").as_uri(),
        str(ROOT / "tests" / "i18n_driver.mjs"),
        str(RUNTIME),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@pytest.fixture(scope="module")
def rt():
    return _run_runtime()


@needs_node
def test_english_is_the_key_with_placeholders_braces_and_numbers(rt):
    e = rt["en"]
    assert e["warns"] == 0 and e["lang"] == "en" and e["dir"] == "ltr"
    assert e["t"] == [
        "Hello",
        "Hi Ann",
        "1,234,567 left",
        "Keep {x} and {braces}",
        "Open",
    ]  # unknown {x} stays, {{ }} are braces
    assert e["tc"] == ["Open", "Hi b"]
    assert e["tn"] == ["0 pages", "1 page", "2 pages", "1,234 pages"]
    assert e["numbers"] == ["1,234,567.891", "50%"]
    assert e["date"] == "5 March 2026"  # en-GB day-month order


@needs_node
def test_langof_reads_the_script_of_user_text(rt):
    assert rt["langOf"] == ["en", "hi", "ml", "hi", None, None, None]


@needs_node
def test_an_absent_or_broken_block_means_english_with_one_warning(rt):
    assert len(rt["broken"]) == 4
    for b in rt["broken"]:
        assert b == {"warns": 1, "lang": "en", "t": "Hi 1", "tn": "a", "locale": "en-GB"}


@needs_node
def test_hindi_table_context_keys_and_plurals(rt):
    h = rt["hi"]
    assert h["warns"] == 0 and h["lang"] == "hi" and h["script"] == "indic"
    assert h["t"] == [
        "सहेजें",
        "Open",
        "Unknown 2",
        "Weird",
    ]  # plain "Open" has no entry, so the key; an object value is not a string
    assert h["tc"] == [
        "खोलें",
        "Open",
    ]  # the context key hits, another context falls back to the text
    assert h["tn"] == [
        "ONE 0",
        "ONE 1",
        "OTHER 2",
        "OTHER 1,00,000",
    ]  # hi: one is 0 and 1; Indian grouping, Latin digits
    assert h["tnOnlyOther"] == ["सब 1", "सब 5"]  # no `one` form: other
    assert h["tnMissing"] == ["1 note", "2 notes"]  # no entry: English by n === 1


@needs_node
def test_malayalam_one_is_only_for_1_and_chinese_has_no_one(rt):
    assert rt["ml"]["tn"] == ["OTHER 0", "ONE 1", "OTHER 2"]
    assert rt["zh"]["tn"] == ["0 页", "1 页", "2 页"] and rt["zh"]["dir"] == "ltr"


@needs_node
def test_fmt_follows_the_page_locale_with_latin_digits(rt):
    assert (
        rt["hi"]["num"] == "12,34,567.891"
        and rt["ml"]["num"] == "12,34,567.891"
        and rt["zh"]["num"] == "1,234,567.891"
    )
    assert "मार्च" in rt["hi"]["date"] and "2026" in rt["hi"]["date"]
    assert (
        "2026" in rt["ml"]["date"]
        and "March" not in rt["ml"]["date"]
        and rt["ml"]["date"] != rt["en"]["date"]
    )
    assert rt["badLocale"] == {"n": "1,234.5", "lang": "xx", "warns": 0}


@needs_node
def test_tr_puts_nodes_in_placeholders_and_never_builds_markup(rt):
    t = rt["tr"]
    assert t["nodes"] == "Press <kbd> to save" and t["strings"] == "Hi A and 7"
    assert t["unknown"] == "A {x} B" and t["braces"] == "{a} Z"
    assert t["wrapped"] == [
        ["frag", True]
    ]  # a node comes back in a keyed fragment holding the very same node
    assert t["only"] == 1
    # a translation that starts with the placeholder drops the empty string before it
    assert rt["hi"]["tr"][1] == " दबाएँ" and rt["hi"]["tr"][0]["type"] == "frag"
    assert rt["hi"]["trEn"] == ["Hello ", "there"]


@needs_node
def test_ago_keeps_the_cutoffs_and_takes_its_words_from_the_locale(rt):
    a = rt["ago"]
    assert (a["today"], a["yest"], a["three"]) == ("today", "yesterday", "3 days ago")
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", a["ten"]) and a["tenHours"] == "10 days ago"
    assert a["h5"] == "5 hours ago" and a["h0"] == "this hour" and a["d2h"] == "2 days ago"
    assert a["bad"] == "" and a["badDate"] == ""
    h = rt["agoHi"]
    assert (
        h["today"] != "today"
        and h["yest"] != "yesterday"
        and h["three"] != "3 days ago"
        and re.fullmatch(r"\d{4}-\d\d-\d\d", h["ten"])
    )


def test_the_runtime_source_keeps_its_rules():
    src = RUNTIME.read_text(encoding="utf-8")
    assert not re.search(
        r"\bfetch\(|innerHTML|createElement\(\s*['\"]style|document\.head|XMLHttpRequest", src
    )
    assert "-u-nu-latn" in src  # digits stay Latin
    assert src.count("document.getElementById('strings')") == 1


# ---- the extractor ----


def _strings(src: Path, *args: str, out: Path | None = None, lang_dir: Path | None = None):
    cmd = [NODE, str(EXTRACTOR), "--src", str(src), *args]
    if out is not None:
        cmd += ["--out", str(out)]
    if lang_dir is not None:
        cmd += ["--lang-dir", str(lang_dir)]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=120)


@needs_node
@needs_vite
def test_the_extractor_finds_keys_pages_files_and_plurals(tmp_path):
    out = tmp_path / "keys.json"
    r = _strings(FIX / "good", out=out)
    assert r.returncode == 0, r.stderr
    got = json.loads(out.read_text(encoding="utf-8"))
    app = lambda f: {"where": ["app"], "files": [f"src/{f}"], "plural": False}  # noqa: E731
    assert got == {
        "Due for review": {"where": ["dash"], "files": ["src/dash.tsx"], "plural": False},
        "Literal {{braces}} for {name}": app("Screen.tsx"),
        "Press {key} to save": app("Screen.tsx"),  # tr, imported under another name
        "Save": {
            "where": ["app", "dash"],
            "files": ["src/shared.tsx"],
            "plural": False,
        },  # reached from two entries
        "Template text": app("Screen.tsx"),  # a template literal without expressions
        "Today’s wrap-up": app("Screen.tsx"),
        "Type a note": {"where": ["capture"], "files": ["src/capture.ts"], "plural": False},
        "button::Open": app("Screen.tsx"),
        "{n} page | {n} pages": {**app("Screen.tsx"), "plural": True},
    }
    assert list(got) == sorted(
        got
    )  # stable order; a `t` imported from elsewhere (notmine.tsx) adds nothing
    assert out.read_bytes().endswith(b"}\n") and b"\r" not in out.read_bytes()
    # --check agrees with what was written, and fails after an edit
    assert _strings(FIX / "good", "--check", out=out).returncode == 0
    out.write_text("{}\n", encoding="utf-8")
    c = _strings(FIX / "good", "--check", out=out)
    assert c.returncode == 1 and "stale" in c.stderr


@needs_node
@needs_vite
def test_the_extractor_rejects_non_literals_and_the_reserved_sequences(tmp_path):
    out = tmp_path / "keys.json"
    r = _strings(FIX / "bad", out=out)
    assert r.returncode == 1 and not out.exists()  # nothing is written from a bad tree
    lines = r.stderr.splitlines()
    for loc in (
        "dynamic.tsx:4",
        "dynamic.tsx:5",
        "dynamic.tsx:6",
        "dynamic.tsx:7",
    ):  # a variable, a variable in tn, `${}`, a concatenation
        assert any(ln.startswith(loc) and "string literals" in ln for ln in lines), loc
    expect = {
        "reserved.tsx:3": "' | ' is reserved",
        "reserved.tsx:4": "'::' is reserved",
        "reserved.tsx:5": "'::' is reserved",
        "reserved.tsx:6": "lowercase word",
        "reserved.tsx:7": "placeholder is {letters}",
        "reserved.tsx:8": "' | ' is reserved",
        "namespace.tsx:1": "by name",
        "orphan.tsx:3": "not reached",
    }
    for loc, why in expect.items():
        assert any(ln.startswith(loc) and why in ln for ln in lines), (loc, lines)
    assert len(lines) == 12


@needs_node
@needs_vite
def test_the_literal_lint_flags_jsx_text_and_text_attributes(tmp_path):
    none = tmp_path / "none.json"
    none.write_text("{}", encoding="utf-8")
    r = _strings(FIX / "lint", "--report", "--allow", str(none))
    assert r.returncode == 0  # report mode never fails the run
    assert r.stdout.splitlines() == [
        'main.tsx:4: title "Hello there"',
        'main.tsx:4: text "Plain words"',
        'main.tsx:5: text "literal in braces"',
        'main.tsx:5: text "Yes"',
        'main.tsx:6: placeholder "Type here"',
        "unwrapped literals: 5",
    ]
    # the allow list takes exact texts, globally or per file; --strict fails on what is left
    s = _strings(FIX / "lint", "--strict", "--allow", str(FIX / "lint" / "allow.json"))
    assert s.returncode == 1
    assert (
        s.stdout.splitlines()[-1] == "unwrapped literals: 3"
        and '"Yes"' not in s.stdout
        and '"Plain words"' not in s.stdout
    )


@needs_node
@needs_vite
def test_rename_changes_the_key_in_every_language_file_in_place(tmp_path):
    langs = tmp_path / "lang"
    langs.mkdir()
    meta = {"code": "hi"}
    (langs / "hi.json").write_text(
        json.dumps(
            {"@meta": meta, "a": "1", "Old text": "पुराना", "z": "3"}, ensure_ascii=False, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    (langs / "ml.json").write_text(
        json.dumps({"@meta": meta, "Old text": {"one": "x", "other": "y"}}, indent=2) + "\n",
        encoding="utf-8",
    )
    (langs / "en.json").write_text(json.dumps({"@meta": meta}) + "\n", encoding="utf-8")
    (langs / "keys.json").write_text("{}\n", encoding="utf-8")
    r = _strings(FIX / "good", "--rename", "Old text", "New text", lang_dir=langs)
    assert r.returncode == 0, r.stderr
    hi = json.loads((langs / "hi.json").read_text(encoding="utf-8"))
    assert (
        list(hi) == ["@meta", "a", "New text", "z"] and hi["New text"] == "पुराना"
    )  # same place, same value
    assert json.loads((langs / "ml.json").read_text(encoding="utf-8"))["New text"] == {
        "one": "x",
        "other": "y",
    }
    assert (langs / "en.json").read_text(encoding="utf-8") == json.dumps(
        {"@meta": meta}
    ) + "\n"  # no such key: untouched
    assert (langs / "keys.json").read_text(encoding="utf-8") == "{}\n"
    # a name that already exists is refused, and nothing is half-written
    (langs / "ml.json").write_text(
        json.dumps({"@meta": meta, "Old text": "p", "Taken": "q"}) + "\n", encoding="utf-8"
    )
    before = (langs / "hi.json").read_text(encoding="utf-8")
    (langs / "hi.json").write_text(before.replace("New text", "Old text"), encoding="utf-8")
    bad = _strings(FIX / "good", "--rename", "Old text", "Taken", lang_dir=langs)
    assert bad.returncode == 1 and "already exists" in bad.stderr
    assert "Old text" in (langs / "hi.json").read_text(encoding="utf-8")


@needs_node
@needs_vite
def test_keys_json_matches_the_web_source():
    """The committed keys.json is what a fresh run writes (CI has the same check as `npm run strings:check`)."""
    r = subprocess.run(
        [NODE, str(EXTRACTOR), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert r.returncode == 0, r.stderr


@needs_node
@needs_vite
def test_no_text_literal_is_left_in_the_web_source():
    """Done bar 1: `npm run strings -- --strict` exits 0 with the committed allow list, and that list
    stays short (ids, class names and codes are not text; real text is a handful of names and samples)."""
    r = subprocess.run(
        [NODE, str(EXTRACTOR), "--strict"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert r.returncode == 0, "wrap these in t/tn/tc (or allow them with a reason):\n" + r.stdout
    allow = json.loads(
        (ROOT / "web" / "scripts" / "strings-allow.json").read_text(encoding="utf-8")
    )
    shown = [
        s
        for k, v in allow.items()
        # not shown text (_not_shown: prompts, group keys); city names are place-name data
        if k not in ("_why", "_not_shown", "src/cities.ts")
        for s in v
        if re.search(r"[A-Za-z]{3}", s) and not re.fullmatch(r"[a-z{}][\w{} .:/-]*", s)
    ]
    assert len(shown) < 40, shown


@needs_node
@needs_vite
def test_the_literal_lint_flags_a_sentence_outside_jsx_but_not_a_wrapped_or_compared_one(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "main.ts").write_text(
        "import { t } from './i18n';\n"
        "const a = 'A bare sentence here.';\n"  # flagged
        "const b = t('A wrapped sentence here.');\n"
        "if (a === 'Compared to this text.') console.log('Logged for developers.');\n"
        "const c = `Template with ${a} inside.`;\n",  # flagged
        encoding="utf-8",
    )
    none = tmp_path / "none.json"
    none.write_text("{}", encoding="utf-8")
    r = _strings(src, "--strict", "--allow", str(none))
    assert r.returncode == 1
    assert [ln.split(" prose ")[0] for ln in r.stdout.splitlines() if " prose " in ln] == [
        "main.ts:2:",
        "main.ts:5:",
    ], r.stdout
