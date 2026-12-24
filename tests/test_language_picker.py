"""The language picker: the rule that turns the languages a person writes in into a search
model, its Setup routes, the vector-store stamp and the TLS retry of the model download.
Nothing is downloaded: the fetch is faked and `actions._popen` raises if it is reached."""

import sys
from contextlib import closing
from types import SimpleNamespace

import pytest
from _app_helpers import app as app
from _app_helpers import call
from _app_helpers import vault as vault
from typer.testing import CliRunner

from keepfold import langpack, semantic, taint, vecstore
from keepfold.app import actions
from keepfold.cli import app as cli_app
from keepfold.cli import model as cli_model
from keepfold.semantic import languages, vector_cache

pytestmark = pytest.mark.usefixtures("home")


def test_english_alone_keeps_fast():
    for codes in ([], ["en"]):
        got = languages.pick(codes, 32)
        assert (got["preset"], got["why"]) == ("fast", "english")


def test_an_indian_language_takes_meaning_when_the_memory_allows():
    assert languages.pick(["bn", "en"], 16)["preset"] == "meaning"
    assert languages.pick(["bn", "en"], None)["preset"] == "meaning"  # unknown memory: allowed
    low = languages.pick(["bn", "en"], 4)
    assert (low["preset"], low["why"]) == ("fast", "low_ram")


def test_a_language_with_no_bench_row_is_flagged():
    assert languages.pick(["bn", "hi"], 16)["unmeasured"] == []
    assert languages.pick(["or", "bn"], 16)["unmeasured"] == ["Odia"]


def test_a_big_download_warns(monkeypatch):
    assert languages.pick(["bn"], 16)["warn"] is False
    monkeypatch.setitem(semantic.PRESETS["meaning"], "mb", 450)
    assert languages.pick(["bn"], 16)["warn"] is True


def test_the_picker_offers_english_and_indian_languages_only_each_with_a_pack():
    codes = {m["code"] for m in languages.offered()}
    assert {"en", "hi", "ml"} <= codes and "zh" not in codes
    assert codes - {"en", "hi", "ml"} <= set(langpack.codes())
    assert set(semantic.PRESETS["meaning"]["covers"]) >= codes


def test_only_offered_codes_pass():
    assert languages.valid(["en", "bn", "en"]) == ["en", "bn"]
    for bad in (["xx"], "bn", [1], None):
        with pytest.raises(ValueError):
            languages.valid(bad)


# ---- the Setup routes ------------------------------------------------------------------------


def test_the_routes_save_the_choice_and_download_nothing(app, monkeypatch):
    def no(*a, **k):
        raise AssertionError("the picker started a process")

    monkeypatch.setattr(actions, "_popen", no)
    monkeypatch.setattr("keepfold.app.hardware_probe._ram_gb", lambda: 16.0)
    card = call(app, "GET", "/api/setup")[1]["embed"]["languages"]
    assert card["chosen"] == [] and card["pick"]["preset"] == "fast"
    code, got, _, _ = call(app, "POST", "/api/setup/languages", {"languages": ["bn", "or"]})
    assert code == 200 and got["pick"]["preset"] == "meaning"
    assert got["pick"]["unmeasured"] == ["Odia"]
    assert taint.config()["languages"] == ["bn", "or"]
    assert call(app, "GET", "/api/setup")[1]["embed"]["languages"]["chosen"] == ["bn", "or"]


@pytest.mark.parametrize("body", [{"languages": ["xx"]}, {"languages": "bn"}, {}, {"a": 1}])
def test_the_route_refuses_a_bad_body(app, body):
    assert call(app, "POST", "/api/setup/languages", body)[0] == 400


# ---- the vector store's stamp ----------------------------------------------------------------


def _store(root, model, dim=4):
    (root / ".keepfold").mkdir(exist_ok=True)
    return closing(vector_cache._connect(root, dim, model=model))


def test_the_stamp_holds_the_prefixes_the_pooling_and_the_runtime():
    want = vector_cache._want(768, semantic.PRESETS["meaning"]["model"])
    assert want["query"] == semantic.PRESETS["meaning"]["query"]
    assert want["pool"] == "export" and "runtime" in want
    assert vector_cache._want(384)["pool"] == "cls"


def test_an_old_stamp_is_upgraded_in_place_not_emptied(tmp_path):
    with _store(tmp_path, semantic.MODEL) as con:
        vecstore.set_meta(con, "settings", vector_cache._legacy(4, semantic.MODEL))
        vecstore.set_meta(con, "complete", True)
    with _store(tmp_path, semantic.MODEL) as con:
        assert vecstore.get_meta(con, "settings") == vector_cache._want(4, semantic.MODEL)
        assert vecstore.get_meta(con, "complete") is True


def test_another_onnxruntime_minor_does_not_rebuild(tmp_path):
    with _store(tmp_path, semantic.MODEL) as con:
        vecstore.set_meta(con, "complete", True)
        vecstore.set_meta(con, "settings", {**vector_cache._want(4), "runtime": "0.0"})
    assert (con2 := vector_cache._connect(tmp_path, 4, write=False)) is not None  # a dry run too
    con2.close()
    with _store(tmp_path, semantic.MODEL) as con:
        assert vecstore.get_meta(con, "complete") is True  # nothing was emptied
        assert vecstore.get_meta(con, "settings")["runtime"] == vector_cache._runtime()


def test_other_prefixes_empty_the_store_and_drop_the_complete_mark(tmp_path):
    with _store(tmp_path, semantic.MODEL) as con:
        vecstore.set_meta(con, "complete", True)
        vecstore.set_meta(con, "settings", {**vector_cache._want(4), "query": "other: "})
    with _store(tmp_path, semantic.MODEL) as con:
        assert vecstore.get_meta(con, "settings") == vector_cache._want(4)
        assert vecstore.get_meta(con, "complete") is None


# ---- the download: one retry after a TLS failure ---------------------------------------------


@pytest.fixture
def fetch(monkeypatch):
    """`_fetch_search_model` faked: it raises each error in `errors` once, then returns."""
    errors, calls = [], []

    def fake(p, models_dir):
        calls.append(p)
        if errors:
            raise errors.pop(0)
        return object()

    monkeypatch.setattr(cli_model, "_fetch_search_model", fake)
    monkeypatch.setattr(cli_model, "_download_setup", lambda: None)
    monkeypatch.delenv("HF_HUB_DISABLE_XET", raising=False)  # restored at teardown
    monkeypatch.setitem(sys.modules, "huggingface_hub.constants", SimpleNamespace())
    semantic.models_dir().mkdir(parents=True)
    return errors, calls


def test_a_tls_failure_is_retried_once_without_xet(fetch):
    errors, calls = fetch
    errors.append(RuntimeError("SSL: CERTIFICATE_VERIFY_FAILED"))
    out = CliRunner().invoke(cli_app, ["model", "download"])
    assert len(calls) == 2 and "plain route" in out.output
    assert sys.modules["huggingface_hub.constants"].HF_HUB_DISABLE_XET is True


def test_a_second_tls_failure_stops_with_the_plain_sentence(fetch):
    errors, calls = fetch
    errors += [RuntimeError("ssl handshake"), RuntimeError("ssl handshake")]
    out = CliRunner().invoke(cli_app, ["model", "download"])
    assert out.exit_code == 1 and len(calls) == 2 and "blocked huggingface.co" in out.output


def test_another_failure_is_not_retried(fetch):
    errors, calls = fetch
    errors.append(RuntimeError("read timed out"))
    out = CliRunner().invoke(cli_app, ["model", "download"])
    assert out.exit_code == 1 and len(calls) == 1
