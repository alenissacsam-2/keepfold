"""keepfold.i18n: the core, the language files and the completeness rules (plan)."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from keepfold import i18n

SRC = Path(i18n.__file__).parent
REAL = i18n.DIR
META_FIELDS = {
    "code",
    "name",
    "english",
    "locale",
    "dir",
    "script",
    "status",
    "coverage",
    "plural_one",
    "reviewed",
}
BRACES = re.compile(r"\{([A-Za-z]+)\}")


def put(d: Path, code: str, entries: dict | None = None, **meta) -> None:
    m = {
        "code": code,
        "name": code,
        "english": code,
        "locale": f"{code}-XX",
        "dir": "ltr",
        "script": "latin",
        "status": "machine draft",
        "coverage": "full",
        "plural_one": [1],
        "reviewed": [],
        **meta,
    }
    (d / f"{code}.json").write_text(
        json.dumps({"@meta": m, **(entries or {})}, ensure_ascii=False), encoding="utf-8"
    )


@pytest.fixture
def lang_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "DIR", tmp_path)
    for var in ("KEEPFOLD_DEV", "KEEPFOLD_PSEUDO"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


# ---- the real files: rules ----


def real_langs() -> list[str]:
    return sorted(p.stem for p in REAL.glob("*.json") if p.stem not in i18n.NOT_LANGUAGES)


def load(code: str) -> dict:
    return json.loads((REAL / f"{code}.json").read_text(encoding="utf-8"))


def web_keys() -> dict:
    p = REAL / "keys.json"  # written by slice; absent until it lands
    if not p.exists():
        return {}
    d = json.loads(p.read_text(encoding="utf-8"))
    return d.get("keys", d)


def _declared_keys(tree: ast.Module) -> set[str]:
    """The texts a module lists in `I18N_KEYS = (NAME, "literal", ...)`: constants it defines and
    another module words with i18n.t(mod.NAME), and literals."""
    consts = {
        n.targets[0].id: n.value.value
        for n in tree.body
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and isinstance(n.value, ast.Constant)
        and isinstance(n.value.value, str)
    }
    listed = [
        e
        for n in tree.body
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == "I18N_KEYS"
        for e in n.value.elts
    ]
    names = {consts[e.id] for e in listed if isinstance(e, ast.Name) and e.id in consts}
    # a text listed as a literal (cli/messages.py: texts worded where they print, not where raised)
    return names | {e.value for e in listed if isinstance(e, ast.Constant)}


def python_keys() -> set[str]:
    """Keys of t/tn/tc calls with literal arguments, in modules that import keepfold.i18n."""
    out: set[str] = set()
    for path in SRC.rglob("*.py"):
        if path == Path(i18n.__file__):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        out.update(_declared_keys(tree))
        if not any(
            (isinstance(n, ast.ImportFrom) and (n.module or "").endswith("i18n"))
            or (isinstance(n, ast.Import) and any(a.name.endswith("i18n") for a in n.names))
            for n in ast.walk(tree)
        ):
            continue
        # module-level NAME = "text" or NAME = {k: "text"}, for t(NAME) and t(NAME[k])
        consts: dict[str, str | list[str]] = {}
        for n in tree.body:
            if not (isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)):
                continue
            v = n.value
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                consts[n.targets[0].id] = v.value
            elif (
                isinstance(v, ast.Dict)
                and v.values
                and all(isinstance(x, ast.Constant) and isinstance(x.value, str) for x in v.values)
            ):
                consts[n.targets[0].id] = [x.value for x in v.values]
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            name = (
                f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
            )
            lits = [
                a.value for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str)
            ]
            a0 = n.args[0] if n.args else None
            if name == "t" and isinstance(a0, ast.Name) and isinstance(consts.get(a0.id), str):
                out.add(consts[a0.id])
            elif (
                name == "t"
                and isinstance(a0, ast.Subscript)
                and isinstance(a0.value, ast.Name)
                and isinstance(consts.get(a0.value.id), list)
            ):
                out.update(consts[a0.value.id])
            elif name == "t" and n.args and lits[:1]:
                out.add(lits[0])
            elif name == "tc" and len(lits) >= 2:
                out.add(f"{lits[0]}::{lits[1]}")
            elif name == "tn" and len(n.args) >= 3:
                s = [a.value for a in n.args[1:3] if isinstance(a, ast.Constant)]
                if len(s) == 2:
                    out.add(f"{s[0]} | {s[1]}")
    return out


def glossary() -> list[dict]:
    return json.loads((REAL / "glossary.json").read_text(encoding="utf-8"))


CHILLU = str.maketrans("ൺൻർൽൾ", "ണനറലള")


def stem(word: str) -> str:
    """Malayalam inflects on the stem: പേജ് -> പേജുകൾ, സ്വകാര്യം -> സ്വകാര്യ, ഫോൾഡർ -> ഫോൾഡറിൽ."""
    s = word.rstrip("\u0d4d\u0d02")
    return s[:-1] + s[-1:].translate(CHILLU)


def check_table(code: str, table: dict, known: set[str], gloss: list[dict]) -> list[str]:
    """Every rule for one language table; returns the problems."""
    bad: list[str] = []
    meta = table.get("@meta", {})
    if set(meta) != META_FIELDS:
        return [f"1: @meta fields {sorted(set(meta) ^ META_FIELDS)}"]
    if meta["code"] != code:
        bad.append("1: code")
    if not re.fullmatch(r"[a-z]{2,3}-[A-Z]{2}", meta["locale"]) or meta["dir"] not in (
        "ltr",
        "rtl",
    ):
        bad.append("1: locale or dir")
    if meta["coverage"] not in ("partial", "full") or meta["status"] not in (
        "machine draft",
        "partly reviewed",
        "reviewed",
    ):
        bad.append("1: coverage or status")
    po = meta["plural_one"]
    if not (isinstance(po, list) and all(isinstance(x, int) for x in po)):
        bad.append("1: plural_one")
    entries = {k: v for k, v in table.items() if k != "@meta"}
    for k in entries:
        if k not in known:
            bad.append(f"2: stale key {k!r}")
    if meta["coverage"] == "full":
        bad += [f"3: missing {k!r}" for k in sorted(known - set(entries))]
    forms = {"one", "other"} if meta["plural_one"] else {"other"}
    # longest first: "Claude Code" must match before "Claude"
    keep_words = sorted((g["en"] for g in gloss if g.get("keep")), key=len, reverse=True)
    for k, v in entries.items():
        plural = " | " in k
        if plural != isinstance(v, dict):
            bad.append(f"5: shape {k!r}")
            continue
        if plural and set(v) != forms:
            bad.append(f"5: forms {k!r}")
        strings = list(v.values()) if isinstance(v, dict) else [v]
        names = set(BRACES.findall(k))
        for s in strings:
            if not isinstance(s, str) or not s.strip():
                bad.append(f"7: empty {k!r}")
                continue
            if set(BRACES.findall(s)) != names:
                bad.append(f"4: placeholders {k!r}")
            plain = k.split("::", 1)[-1]
            # a command placeholder or "https" already in the English key may stay in the value
            if any(s.count(m) > plain.count(m) for m in ("<", "](", "http")):
                bad.append(f"6: markup {k!r}")
            # placeholders first: "\W" alone would strip the braces and leave the names
            rest = re.sub(
                r"\{\w+\}|\d+|" + "|".join(re.escape(w) for w in keep_words) + r"|\W|\|", "", plain
            )
            # "English" is its own name in its own script, so the value is the key (language chips)
            if s == plain and rest and k != "English":
                bad.append(f"7: untranslated {k!r}")
        text = " ".join(strings)
        for g in gloss:
            if g.get("keep") or code not in g:
                continue
            en = BRACES.sub("", k.split("::", 1)[-1])  # "{topic}" is a value, not the word
            hit = (
                en.lower() == g["en"].lower()
                if g.get("whole")
                else re.search(
                    rf"\b{re.escape(g['en'])}\b", en, 0 if g.get("case") else re.IGNORECASE
                )
            )
            if hit and g[code] not in text and stem(g[code]) not in text:
                bad.append(f"8: glossary {g['en']!r} in {k!r}")
    return bad


@pytest.mark.parametrize("code", real_langs())
def test_real_language_files_pass_the_rules(code):
    known = set(web_keys()) | python_keys()
    assert check_table(code, load(code), known, glossary()) == []


def test_real_files_metadata():
    """English is the keys, so en.json stays metadata only; hi and ml grow to full drafts."""
    assert real_langs() == ["en", "hi", "ml"]
    assert list(load("en")) == ["@meta"] and load("en")["@meta"]["coverage"] == "partial"
    for code in ("hi", "ml"):
        t = load(code)
        assert t["@meta"]["coverage"] == "full" and len(t) > 1  # done bar 3
    assert load("hi")["@meta"]["plural_one"] == [0, 1]
    assert load("ml")["@meta"]["plural_one"] == [1]


def test_glossary_rows():
    g = glossary()
    for row in g:
        assert row["keep"] or {"hi", "ml"} <= set(row)
    assert {r["en"] for r in g if r["keep"]} >= {"Keepfold", "MCP", "//pref:", "GB"}
    assert {r["en"] for r in g if not r["keep"]} >= {"notes folder", "Brain", "Safe mode", "Status"}


def test_rules_catch_bad_tables():
    known = {"Save {n} | Saves {n}", "Open {name}", "Hello"}
    g = [{"en": "Hello", "hi": "नमस्ते", "keep": False}, {"en": "Keepfold", "keep": True}]
    ok = {
        "@meta": {**load("hi")["@meta"], "coverage": "full"},
        "Save {n} | Saves {n}": {"one": "{n} सहेजें", "other": "{n} सहेजें"},
        "Open {name}": "{name} खोलें",
        "Hello": "नमस्ते",
    }
    assert check_table("hi", ok, known, g) == []

    def bad(**edit):
        t = json.loads(json.dumps(ok))
        t.update(edit)
        return check_table("hi", t, known, g)

    assert any(p.startswith("2") for p in bad(Stale="x"))
    full = json.loads(json.dumps(ok))
    del full["Hello"]
    assert any(p.startswith("3") for p in check_table("hi", full, known, g))
    full["@meta"]["coverage"] = "partial"
    assert check_table("hi", full, known, g) == []  # rule 3 only when full
    assert any(p.startswith("4") for p in bad(**{"Open {name}": "{nam} खोलें"}))
    assert any(p.startswith("5") for p in bad(**{"Open {name}": {"other": "x"}}))
    assert any(p.startswith("5") for p in bad(**{"Save {n} | Saves {n}": {"other": "{n}"}}))
    assert any(p.startswith("6") for p in bad(Hello="<b>नमस्ते</b>"))
    assert any(p.startswith("6") for p in bad(Hello="http://x नमस्ते"))
    assert any(p.startswith("7") for p in bad(Hello=" "))
    assert any(p.startswith("7") for p in bad(**{"Open {name}": "Open {name}"}))
    assert any(p.startswith("8") for p in bad(Hello="hola"))
    t = json.loads(json.dumps(ok))
    del t["@meta"]["dir"]
    assert check_table("hi", t, known, g)[0].startswith("1")
    zh = {
        "@meta": {**ok["@meta"], "code": "zh", "plural_one": []},
        "Save {n} | Saves {n}": {"one": "{n}", "other": "{n} 保存"},
    }
    assert any(p.startswith("5") for p in check_table("zh", zh, known, g))


def test_python_key_scan_reads_literals(tmp_path, monkeypatch):
    mod = tmp_path / "m.py"
    mod.write_text(
        "from keepfold.i18n import t, tn, tc\n"
        "t('Quit'); tc('button', 'Open'); tn(n, '{n} page', '{n} pages')\n"
        "t(var)\n"
        "SAVES = ('Recent ' 'saves')\nFIX = {'a': 'Setup → Notes folder.'}\n"
        "t(SAVES); t(FIX[k])\n",
        encoding="utf-8",
    )
    monkeypatch.setitem(python_keys.__globals__, "SRC", tmp_path)
    assert python_keys() == {
        "Quit",
        "button::Open",
        "{n} page | {n} pages",
        "Recent saves",
        "Setup → Notes folder.",
    }


def test_plural_one_agrees_with_intl():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    v = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int(v.strip().lstrip("v").split(".")[0]) < 22:
        pytest.skip("node 22+ needed")
    for code in real_langs():
        m = load(code)["@meta"]
        js = (
            "const r=new Intl.PluralRules(process.argv[1]);"
            "console.log(JSON.stringify([...Array(201).keys()].filter(n=>r.select(n)==='one')))"
        )
        out = subprocess.run(
            [node, "-e", js, m["locale"]], capture_output=True, text=True, check=True
        ).stdout
        assert json.loads(out) == [n for n in range(201) if n in m["plural_one"]], code


# ---- the core ----


def test_t_tn_tc_english_fallback(lang_dir):
    put(lang_dir, "en", coverage="full")
    assert i18n.t("Quit") == "Quit"
    assert i18n.t("{n} left", n=3) == "3 left"
    assert i18n.t("a {{b}} {x}") == "a {b} {x}"  # unknown placeholder survives, braces unescape
    assert (
        i18n.t(
            "bad {",
        )
        == "bad {"
    )
    assert i18n.tc("button", "Open") == "Open"
    assert i18n.tn(1, "{n} page", "{n} pages") == "1 page"
    assert i18n.tn(0, "{n} page", "{n} pages") == "0 pages"
    assert i18n.tn(2, "{n} page", "{n} pages") == "2 pages"


def test_translation_lookup_and_plurals(lang_dir, monkeypatch):
    put(
        lang_dir,
        "hi",
        {
            "Quit": "बाहर",
            "Open {name}": "{name} खोलें",
            "button::Open": "खोलें",
            "{n} page | {n} pages": {"one": "{n} पेज (एक)", "other": "{n} पेज"},
        },
        plural_one=[0, 1],
    )
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    assert i18n.t("Quit") == "बाहर"
    assert i18n.t("Open {name}", name="x") == "x खोलें"
    assert i18n.t("Open {name}") == "{name} खोलें"  # bad call cannot raise
    assert i18n.t("Unknown") == "Unknown"
    assert i18n.tc("button", "Open") == "खोलें"
    assert i18n.tc("verb", "Open") == "Open"
    assert i18n.tn(0, "{n} page", "{n} pages") == "0 पेज (एक)"  # Hindi: 0 is "one"
    assert i18n.tn(1, "{n} page", "{n} pages") == "1 पेज (एक)"
    assert i18n.tn(5, "{n} page", "{n} pages") == "5 पेज"
    assert i18n.tn(2, "{n} item", "{n} items") == "2 items"  # key absent: English


def test_broken_translation_falls_back(lang_dir, monkeypatch):
    put(lang_dir, "hi", {"Quit": 5, "{n} x | {n} xs": {"one": 3}})
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    assert i18n.t("Quit") == "Quit"
    assert i18n.tn(1, "{n} x", "{n} xs") == "1 x"
    (lang_dir / "hi.json").write_text("{not json", encoding="utf-8")
    assert i18n.t("Quit") == "Quit"


def test_languages_lists_files_minus_keys_and_glossary(lang_dir, monkeypatch):
    put(lang_dir, "en", coverage="full")
    put(lang_dir, "hi", coverage="full")
    put(lang_dir, "ml", coverage="partial")
    (lang_dir / "keys.json").write_text("{}", encoding="utf-8")
    (lang_dir / "glossary.json").write_text("[]", encoding="utf-8")
    assert [m["code"] for m in i18n.languages()] == ["en", "hi"]
    monkeypatch.setenv("KEEPFOLD_DEV", "1")
    assert [m["code"] for m in i18n.languages()] == ["en", "hi", "ml"]


# ---- resolution order ----


def test_resolution_order(lang_dir, monkeypatch):
    put(lang_dir, "en", coverage="full")
    put(lang_dir, "hi", coverage="full")
    put(lang_dir, "ml", coverage="full")
    put(lang_dir, "ta", coverage="partial")
    monkeypatch.delenv("KEEPFOLD_LANG")  # conftest pins it to en
    monkeypatch.setattr(i18n, "os_languages", lambda *a, **k: ["ml-IN"])
    assert i18n.current({}) == "ml"  # 4: the OS
    monkeypatch.setenv("KEEPFOLD_LANG", "hi")
    assert i18n.current({}) == "hi"  # 3: env beats the OS
    assert i18n.current({"app": {"language": "ml"}}) == "ml"  # 1: config beats env
    assert i18n.current({"app": {"language": "xx"}}) == "hi"  # unknown code ignored
    assert i18n.current({"app": {"language": "../en"}}) == "hi"
    assert i18n.current({"app": {"language": "ta"}}) == "hi"  # partial ignored in config
    monkeypatch.setenv("KEEPFOLD_DEV", "1")
    assert i18n.current({"app": {"language": "ta"}}) == "ta"  # unless dev
    monkeypatch.delenv("KEEPFOLD_LANG")
    monkeypatch.setattr(i18n, "os_languages", lambda *a, **k: [])
    assert i18n.current({}) == "en"


def test_current_reads_the_config_by_default(lang_dir, monkeypatch):
    from keepfold import taint

    put(lang_dir, "hi", coverage="full")
    monkeypatch.setattr(taint, "config", lambda: {"app": {"language": "hi"}})
    assert i18n.current() == "hi"


# ---- OS detection ----


def test_detect_windows(lang_dir, monkeypatch):
    put(lang_dir, "hi", coverage="full")
    put(lang_dir, "ml", coverage="partial")
    monkeypatch.setattr(i18n, "_win_languages", lambda: ["ml-IN", "hi-IN", "en-US"])
    assert i18n.detect("win32", {}) == "hi"  # partial ml skipped
    monkeypatch.setattr(i18n, "_win_languages", lambda: ["en-US", "hi-IN"])
    assert i18n.detect("win32", {}) == "en"
    monkeypatch.setattr(i18n, "_win_languages", lambda: ["fr-FR"])
    assert i18n.detect("win32", {}) == "en"

    def boom():
        raise OSError

    monkeypatch.setattr(i18n, "_win_languages", boom)
    assert i18n.detect("win32", {"LANG": "hi_IN.UTF-8"}) == "hi"  # falls to the env


def test_detect_macos(lang_dir, monkeypatch):
    put(lang_dir, "hi", coverage="full")
    monkeypatch.setattr(i18n, "_mac_languages", lambda: ["hi-IN", "en-IN"])
    assert i18n.detect("darwin", {}) == "hi"

    def no_foundation():
        raise ImportError

    monkeypatch.setattr(i18n, "_mac_languages", no_foundation)
    assert i18n.detect("darwin", {"LANG": "hi_IN.UTF-8"}) == "hi"
    assert i18n.detect("darwin", {}) == "en"


def test_detect_linux_env_order(lang_dir):
    put(lang_dir, "hi", coverage="full")
    put(lang_dir, "ml", coverage="full")
    assert i18n.detect("linux", {"LANGUAGE": "ml:en", "LANG": "hi_IN.UTF-8"}) == "ml"
    assert i18n.detect("linux", {"LC_ALL": "hi_IN.UTF-8", "LANG": "ml_IN"}) == "hi"
    assert i18n.detect("linux", {"LC_MESSAGES": "ml_IN.UTF-8", "LANG": "hi"}) == "ml"
    assert i18n.detect("linux", {"LANG": "C"}) == "en"
    assert i18n.detect("linux", {"LANG": "ml_IN.UTF-8@x"}) == "ml"
    assert i18n.detect("linux", {}) == "en"


# ---- page_table ----

KEYS = {
    "Home": {"where": ["dash"], "files": ["a.tsx"], "plural": False},
    "Settings": {"where": ["app", "capture"], "files": [], "plural": False},
    "{n} page | {n} pages": {"where": ["app", "dash"], "files": [], "plural": True},
}


def test_page_table_filters_by_page(lang_dir):
    put(
        lang_dir,
        "hi",
        {
            "Home": "होम",
            "Settings": "सेटिंग",
            "Gone": "x",
            "{n} page | {n} pages": {"one": "{n} पेज", "other": "{n} पेज"},
        },
    )
    (lang_dir / "keys.json").write_text(json.dumps(KEYS), encoding="utf-8")
    dash = json.loads(i18n.page_table("hi", "dash"))
    assert set(dash) == {"@meta", "Home", "{n} page | {n} pages"}
    assert dash["@meta"]["code"] == "hi"
    assert set(json.loads(i18n.page_table("hi", "capture"))) == {"@meta", "Settings"}
    assert "होम" in i18n.page_table("hi", "dash")  # ensure_ascii=False
    put(lang_dir, "en")
    assert list(json.loads(i18n.page_table("en", "app"))) == ["@meta"]
    assert json.loads(i18n.page_table("nope", "app"))["@meta"]["code"] == "en"


def test_page_table_without_keys_json_is_meta_only(lang_dir):
    put(lang_dir, "hi", {"Home": "होम"})
    assert list(json.loads(i18n.page_table("hi", "dash"))) == ["@meta"]


def test_page_table_cannot_end_the_script_element(lang_dir):
    put(lang_dir, "hi", {"Home": "</script><script>alert(1)</script> <!-- http://x.test"})
    (lang_dir / "keys.json").write_text(json.dumps(KEYS), encoding="utf-8")
    block = i18n.page_table("hi", "dash")
    assert "<" not in block and "://" not in block
    assert "</script" not in block.lower()
    assert json.loads(block)["Home"].startswith("</script><script>")  # round-trips


# ---- pseudo language ----


def test_pseudo_off_by_default(lang_dir, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_LANG", "qps")
    assert i18n.t("Quit") == "Quit"
    assert "qps" not in [m["code"] for m in i18n.languages()]


def test_pseudo_text(lang_dir, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_PSEUDO", "1")
    monkeypatch.setenv("KEEPFOLD_LANG", "qps")
    s = i18n.pseudo("Open {name} now")
    assert s.startswith("[") and s.endswith("]") and "{name}" in s and "Open" not in s
    assert len(s) >= round(len("Open {name} now") * 1.4)
    assert i18n.t("Open {name}", name="x").startswith("[")
    assert "{name}" not in i18n.t("Open {name}", name="x")
    assert i18n.tn(1, "{n} page", "{n} pages").count("1") == 1
    assert i18n.tn(3, "{n} page", "{n} pages").startswith("[3 ")
    assert i18n.tc("button", "Open").startswith("[")
    assert "qps" in [m["code"] for m in i18n.languages()]


def test_pseudo_page_table(lang_dir, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_PSEUDO", "1")
    (lang_dir / "keys.json").write_text(
        json.dumps({**KEYS, "button::Open": {"where": ["dash"]}}), encoding="utf-8"
    )
    t = json.loads(i18n.page_table("qps", "dash"))
    assert t["@meta"]["code"] == "qps"
    assert t["Home"].startswith("[") and t["button::Open"].startswith("[")
    assert set(t["{n} page | {n} pages"]) == {"one", "other"}
    assert "{n}" in t["{n} page | {n} pages"]["other"]
