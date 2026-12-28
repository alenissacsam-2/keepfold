"""Language packs (assets/lang): the loader, the schema of every shipped pack, the part of a
pack that `index_cols.FOLDS` hashes, and `scripts/lang_build.py` against the pinned CLDR release
(skipped unless KEEPFOLD_CLDR_DIR points at it)."""

import importlib.util
import itertools
import json
import os
import re
import shutil
import sys
import unicodedata
from pathlib import Path

import pytest

from keepfold import index_cols, langpack

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
SHIPPED = langpack.codes()
FIRST_WAVE = {"bn", "ur", "mr", "te", "ta", "ne"}
RANGE = re.compile(r"[0-9A-F]{4,6}-[0-9A-F]{4,6}")
_CLOCK = itertools.count(10**18, 10**9)


def write_pack(folder: Path, code: str = "xx", scripts=("Beng", "Latn"), **fields) -> Path:
    pack = {
        "@meta": {
            "code": code,
            "english": "Test",
            "name": "Test",
            "scripts": list(scripts),
            "status": "machine draft",
            "reviewed": [],
            "sources": {},
        },
        **fields,
    }
    path = folder / f"{code}.json"
    path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
    os.utime(path, ns=(1, next(_CLOCK)))  # a coarse file clock could give two writes one mtime
    return path


@pytest.fixture
def lang_dir(tmp_path, monkeypatch):
    """An empty pack folder the loader reads instead of the shipped one."""
    monkeypatch.setattr(langpack, "DIR", tmp_path)
    return tmp_path


def test_the_first_wave_ships_one_pack_each():
    assert set(SHIPPED) >= FIRST_WAVE


@pytest.mark.parametrize("code", SHIPPED)
def test_a_shipped_pack_follows_the_schema(code):
    pack = langpack.load(code)  # the loader checks the field names and the required @meta keys
    meta = pack["@meta"]
    assert meta["code"] == code
    assert meta["status"] == "machine draft"
    assert meta["reviewed"] == []
    assert isinstance(meta["sources"]["cldr"], str)
    assert all(RANGE.fullmatch(r) for r in pack.get("script", {}).get("ranges", []))
    assert len(pack["dates"]["weekdays"]) == 7
    assert len(pack["dates"]["months"]) == 12
    assert len(set(pack["dates"]["weekdays"])) == 7
    digits = pack["digits"]
    assert [unicodedata.digit(d) for d in digits] == list(range(10))


@pytest.mark.parametrize("code", SHIPPED)
def test_a_shipped_pack_is_written_the_way_lang_build_writes_it(code):
    raw = (langpack.DIR / f"{code}.json").read_bytes()
    assert b"\r" not in raw
    assert raw == (json.dumps(langpack.load(code), indent=2, ensure_ascii=False) + "\n").encode()


def test_a_pack_is_read_again_when_its_file_changes(lang_dir):
    write_pack(lang_dir, fold={"chars": {}})
    assert langpack.load("xx")["fold"] == {"chars": {}}
    write_pack(lang_dir, fold={"chars": {"a": "b"}})
    assert langpack.load("xx")["fold"] == {"chars": {"a": "b"}}


def test_codes_lists_the_packs_in_order(lang_dir):
    write_pack(lang_dir, "zz")
    write_pack(lang_dir, "aa")
    assert langpack.codes() == ["aa", "zz"]


def test_an_unknown_code_raises_naming_the_file(lang_dir):
    with pytest.raises(langpack.PackError, match=r"qq\.json"):
        langpack.load("qq")


@pytest.mark.parametrize(
    ("text", "complaint"),
    [
        ("{not json", "cannot read"),
        ("[1]", "JSON object"),
        ('{"@meta": {}}', "lacks"),
        ('{"stopword": []}', "unknown fields"),
        ('{"fold": {}}', "no @meta"),
    ],
)
def test_a_bad_pack_raises_naming_the_file(lang_dir, text, complaint):
    (lang_dir / "xx.json").write_text(text, encoding="utf-8")
    with pytest.raises(langpack.PackError, match=r"xx\.json") as err:
        langpack.load("xx")
    assert complaint in str(err.value)


def test_a_pack_whose_meta_code_is_another_language_raises(lang_dir):
    write_pack(lang_dir, "xx")
    shutil.copy(lang_dir / "xx.json", lang_dir / "yy.json")
    with pytest.raises(langpack.PackError, match=r"yy\.json.*'xx'"):
        langpack.load("yy")


def folds_with(lang_dir: Path, **fields) -> str:
    write_pack(lang_dir, **fields)
    return index_cols._folds()


def test_the_index_fields_change_folds_and_the_query_fields_do_not(lang_dir):
    base = folds_with(lang_dir, fold={"chars": {}}, script={"ranges": ["0980-09FF"]})
    assert (
        folds_with(lang_dir, fold={"chars": {"ṭ": "t"}}, script={"ranges": ["0980-09FF"]}) != base
    )
    assert folds_with(lang_dir, fold={"chars": {}}, script={"ranges": ["0900-097F"]}) != base
    # every pack's markers are read by `engaged` while a page is derived, so they are index fields
    assert (
        folds_with(lang_dir, fold={"chars": {}}, script={"ranges": ["0980-09FF"]}, markers=["ami"])
        != base
    )
    for field, value in {
        "stopwords": {"script": ["এবং"], "roman": []},
        "dates": {"n_days_ago": ["{n} din age"], "today": ["aaj"]},
        "digits": "0123456789",
        "negators": ["na"],
    }.items():
        same = folds_with(
            lang_dir, fold={"chars": {}}, script={"ranges": ["0980-09FF"]}, **{field: value}
        )
        assert same == base, field


def test_a_latin_packs_markers_change_folds(lang_dir):
    """The gate that decides which texts `reldates` reads is part of what an index holds."""
    folds = [folds_with(lang_dir, scripts=["Latn"], markers=m) for m in (["yang"], ["aku"])]
    assert folds[0] != folds[1]


@pytest.mark.parametrize("key", langpack.INDEX_DATES)
def test_the_dates_keys_reldates_reads_change_folds(lang_dir, key):
    """reldates adds the days a chat turn names to its search text, so the words it reads are
    part of what an index holds."""
    base = folds_with(lang_dir, fold={"chars": {}}, dates={key: ["a"]})
    assert folds_with(lang_dir, fold={"chars": {}}, dates={key: ["b"]}) != base


def test_per_pack_and_merged_read_a_list_field(lang_dir):
    write_pack(lang_dir, "xx", stopwords={"script": ["a", "b"], "roman": ["c"]}, negators=["n"])
    write_pack(lang_dir, "yy", stopwords={"script": ["b"]}, dates={"today": ["t"]})
    assert langpack.per_pack("stopwords", "script") == {"xx": ("a", "b"), "yy": ("b",)}
    assert langpack.merged("stopwords", "script") == {"a", "b"}
    assert langpack.merged("stopwords", "roman") == {"c"}
    assert langpack.per_pack("negators") == {"xx": ("n",)}
    assert langpack.merged("dates", "today") == {"t"}
    assert langpack.merged("watch") == frozenset()  # no pack says anything about it


def test_loanwords_change_folds(lang_dir):
    base = folds_with(lang_dir, fold={"chars": {}})
    assert folds_with(lang_dir, fold={"chars": {}}, loanwords={"phone": ["ফোন"]}) != base


def test_a_second_pack_changes_folds(lang_dir):
    base = folds_with(lang_dir, fold={"chars": {}})
    write_pack(lang_dir, "yy", fold={"chars": {}})
    assert index_cols._folds() != base


def test_a_bad_pack_gives_a_random_folds_instead_of_an_import_error(lang_dir):
    (lang_dir / "xx.json").write_text("{not json", encoding="utf-8")
    assert index_cols._folds() != index_cols._folds()


def test_folds_is_stable_for_the_shipped_packs():
    assert index_cols._folds() == index_cols.FOLDS


@pytest.fixture(scope="module")
def lang_build():
    spec = importlib.util.spec_from_file_location("lang_build", SCRIPTS / "lang_build.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lang_build"] = mod
    spec.loader.exec_module(mod)
    return mod


def strip_generated(path: Path) -> None:
    """Remove what lang_build makes, so a run has to make it again."""
    pack = json.loads(path.read_text(encoding="utf-8"))
    pack["@meta"].pop("name")
    pack["@meta"]["sources"].pop("cldr")
    pack["dates"].pop("weekdays")
    pack["dates"].pop("months")
    pack.pop("digits")
    path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")


def assert_shipped(lang_build, folder: Path) -> None:
    for code in lang_build.LANGUAGES:
        assert (folder / f"{code}.json").read_bytes() == (
            langpack.DIR / f"{code}.json"
        ).read_bytes()


def test_lang_build_keeps_the_hand_written_fields_and_adds_none(lang_build, tmp_path):
    cldr = os.environ.get("KEEPFOLD_CLDR_DIR")
    if not cldr:
        pytest.skip("KEEPFOLD_CLDR_DIR is not set")
    for code in lang_build.LANGUAGES:
        shutil.copy(langpack.DIR / f"{code}.json", tmp_path)
        strip_generated(tmp_path / f"{code}.json")
    lang_build.build(Path(cldr), tmp_path)
    assert_shipped(lang_build, tmp_path)


def test_lang_build_makes_a_missing_pack(lang_build, tmp_path):
    cldr = os.environ.get("KEEPFOLD_CLDR_DIR")
    if not cldr:
        pytest.skip("KEEPFOLD_CLDR_DIR is not set")
    lang_build.build(Path(cldr), tmp_path)
    assert_shipped(lang_build, tmp_path)


def test_lang_build_merge_keeps_what_it_does_not_own(lang_build):
    cldr = {"name": "N", "version": "1", "weekdays": ["w"] * 7, "months": ["m"] * 12, "digits": "d"}
    old = {
        "@meta": {"status": "reviewed", "sources": {"stopwords": "x"}},
        "dates": {"today": ["aaj"], "weekdays": ["stale"]},
        "stopwords": {"script": ["এবং"]},
    }
    got = lang_build.merge(old, "bn", cldr)
    assert got["@meta"]["status"] == "reviewed"
    assert got["@meta"]["sources"] == {"stopwords": "x", "cldr": "1"}
    assert got["dates"] == {"weekdays": ["w"] * 7, "months": ["m"] * 12, "today": ["aaj"]}
    assert got["stopwords"] == {"script": ["এবং"]}
    assert list(got) == ["@meta", "script", "stopwords", "dates", "digits"]
