"""The optional NLI model tier. Nothing is downloaded and no socket opens: tiny fake
files stand in for the pinned ones, and a fake backend stands in for onnxruntime."""

import hashlib
import json
import socket

import pytest
from typer.testing import CliRunner

from keepfold import flags, nli_model, semantic
from keepfold.cli import app
from keepfold.vault import VaultError

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a socket was opened")

    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


GOOD = {"m.onnx": b"model", "tok.json": b"{}", "config.json": b'{"id2label": {"0": "x"}}'}


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    """A spec pinned to three tiny files; a fake downloader writes them into models_dir()."""
    monkeypatch.setattr(semantic, "models_dir", lambda: tmp_path / "models")
    s = nli_model.Spec(
        "T",
        "org/nli-test",
        "r" * 40,
        {k: hashlib.sha256(v).hexdigest() for k, v in GOOD.items()},
        "m.onnx",
        "tok.json",
        "MIT",
        1,
    )
    data = dict(GOOD)
    calls = []

    def fetch(repo, revision, files):
        calls.append((repo, revision, set(files)))
        snap = nli_model._snap(s)
        for k, v in data.items():
            (snap / k).parent.mkdir(parents=True, exist_ok=True)
            (snap / k).write_bytes(v)

    monkeypatch.setattr(semantic, "_snapshot", fetch)
    monkeypatch.setattr(nli_model, "spec", lambda edition=None: s)
    return s, data, calls


# ---- the pins and the edition -------------------------------------------------------------


def test_both_specs_pin_a_commit_and_a_hash_per_file():
    for s in (nli_model.A, nli_model.B):
        assert len(s.revision) == 40 and int(s.revision, 16) >= 0
        assert s.model in s.sha256 and s.tokenizer in s.sha256 and "config.json" in s.sha256
        assert all(len(h) == 64 and int(h, 16) >= 0 for h in s.sha256.values())
        assert s.licence == "MIT"
    assert "mDeBERTa" in nli_model.A.repo and "MiniLMv2" in nli_model.B.repo
    assert "model_quantized.onnx" in nli_model.A.model and nli_model.B.model == "onnx/model.onnx"


@pytest.mark.parametrize("edition, want", [("student", "A"), ("personal", "A"), ("business", "B")])
def test_the_edition_picks_the_spec(edition, want, monkeypatch):
    monkeypatch.setattr(flags, "edition", lambda: edition)
    assert nli_model.spec().tag == want
    assert nli_model.spec("business").tag == "B" and nli_model.spec("student").tag == "A"


def test_the_edition_in_the_config_picks_the_spec(home):
    (home / ".keepfold").mkdir()
    (home / ".keepfold" / "config.yaml").write_text("edition: business\n", encoding="utf-8")
    assert nli_model.spec().tag == "B"


def test_the_search_presets_are_untouched():
    assert not any(
        "nli" in p.lower() or "xnli" in s["model"].lower() for p, s in semantic.PRESETS.items()
    )


# ---- download, marker, load ---------------------------------------------------------------


def test_missing_or_half_written_is_tier_r_only(pinned):
    s, data, _ = pinned
    assert nli_model.state(s) == "missing" and nli_model.lazy() is None
    semantic._snapshot(s.repo, s.revision, list(s.sha256))  # files, but no marker: half-written
    assert nli_model.state(s) == "missing" and nli_model.lazy() is None
    (nli_model._folder(s) / nli_model.MARKER).write_text("{}", encoding="utf-8")  # wrong pins
    assert nli_model.state(s) == "missing" and nli_model.lazy() is None
    nli_model.seal(s)
    (nli_model._snap(s) / "tok.json").unlink()  # a file gone after the marker
    assert nli_model.state(s) == "missing" and nli_model.lazy() is None


def test_download_writes_the_marker_after_every_hash_matches(pinned):
    s, _, calls = pinned
    nli_model.download(s)
    assert calls == [("org/nli-test", "r" * 40, set(GOOD))]
    m = json.loads((nli_model._folder(s) / nli_model.MARKER).read_text("utf-8"))
    assert m["revision"] == s.revision and set(m["sha256"]) == set(GOOD)
    assert nli_model.state(s) == "ready" and nli_model.state(s, deep=True) == "ready"
    got = nli_model.lazy()
    assert got is not None and got.revision == s.revision


def test_a_bad_hash_deletes_the_file_and_writes_no_marker(pinned):
    s, data, _ = pinned
    data["m.onnx"] = b"evil"
    with pytest.raises(VaultError) as e:
        nli_model.download(s)
    assert e.value.code == "model_mismatch" and "keepfold model download nli" in str(e.value)
    assert not (nli_model._snap(s) / "m.onnx").exists()
    assert not (nli_model._folder(s) / nli_model.MARKER).exists() and nli_model.lazy() is None


def test_a_missing_pinned_file_writes_no_marker(pinned):
    s, data, _ = pinned
    del data["tok.json"]
    with pytest.raises(VaultError):
        nli_model.download(s)
    assert not (nli_model._folder(s) / nli_model.MARKER).exists()


def test_a_new_download_removes_the_old_marker_first(pinned):
    s, data, _ = pinned
    nli_model.download(s)
    data["m.onnx"] = b"evil"
    with pytest.raises(VaultError):
        nli_model.download(s)
    assert nli_model.state(s) == "missing"


def test_a_changed_file_refuses_to_load(pinned):
    s, _, _ = pinned
    nli_model.download(s)
    (nli_model._snap(s) / "m.onnx").write_bytes(b"tampered")
    assert nli_model.state(s) == "ready" and nli_model.state(s, deep=True) == "mismatch"
    model = nli_model.lazy(gate=dict.fromkeys(nli_model.FORMS, True))
    with pytest.raises(VaultError) as e:
        model([("Ann lives in Pune.", "Ann does not live in Pune.")])
    assert e.value.code == "model_mismatch"


def test_the_model_never_loads_while_every_form_is_off(pinned, monkeypatch):
    s, _, _ = pinned
    nli_model.download(s)
    loaded = []
    monkeypatch.setattr(nli_model, "_Onnx", lambda spec: loaded.append(spec))
    model = nli_model.lazy()  # the shipped GATE: nothing recorded for Tier M yet
    assert not any(nli_model.GATE.values())
    assert model([("Ann lives in Pune.", "Ann does not live in Pune.")]) == [False]
    assert loaded == []


# ---- scoring ------------------------------------------------------------------------------


def _model(backend, gate=None, **kw):
    s = nli_model.A
    return nli_model.Model(
        s, gate if gate is not None else dict.fromkeys(nli_model.FORMS, True), backend=backend, **kw
    )


def test_both_directions_and_the_smaller_probability_decides():
    seen = []

    def backend(pairs):
        seen.append(list(pairs))
        return [0.99 if a.startswith("A") else 0.2 for a, _ in pairs]

    pairs = [("A one", "B one"), ("B two", "A two")]
    m = _model(backend)
    assert m.score(pairs) == [0.2, 0.2]  # one way says yes, the other no: min
    assert seen == [pairs, [("B one", "A one"), ("A two", "B two")]]
    assert m(pairs) == [False, False]


def test_a_clash_both_ways_flags_at_the_threshold():
    assert _model(lambda p: [0.95] * len(p))([("a b c", "d e f")]) == [True]
    assert _model(lambda p: [0.89] * len(p))([("a b c", "d e f")]) == [False]
    assert _model(lambda p: [0.89] * len(p), threshold=0.8)([("a b c", "d e f")]) == [True]


def test_a_failed_form_is_gated_off():
    called = []

    def backend(pairs):
        called.append(pairs)
        return [1.0] * len(pairs)

    en, zh = ("Ann lives in Pune.", "Ann lives in Delhi."), ("安在上海工作。", "安不在上海工作。")
    gate = {**dict.fromkeys(nli_model.FORMS, False), "en": True}
    m = _model(backend, gate)
    assert m([zh, en, zh]) == [False, True, False]
    assert all(p == [en] or p == [(en[1], en[0])] for p in called)  # zh never reached it
    gate["zh"] = True  # the table is read at each call
    assert m([zh, en]) == [True, True]
    assert m([("Ann lives in Pune.", "安不在上海工作。")]) == [True]  # both forms on
    gate["en"] = False
    assert m([("Ann lives in Pune.", "安不在上海工作。")]) == [False]  # one off: no pair


def test_close_keeps_a_fake_and_drops_a_loaded_session(pinned, monkeypatch):
    s, _, _ = pinned
    nli_model.download(s)
    made = []

    class Fake:
        def __init__(self, spec):
            made.append(spec)

        def __call__(self, pairs):
            return [1.0] * len(pairs)

    monkeypatch.setattr(nli_model, "_Onnx", Fake)
    m = nli_model.lazy(gate=dict.fromkeys(nli_model.FORMS, True))
    pair = [("Ann lives in Pune.", "Ann lives in Delhi.")]
    assert m(pair) == [True] and m(pair) == [True] and made == [s]  # loaded once
    m.close()
    assert m(pair) == [True] and made == [s, s]  # a new tick loads it again


@pytest.mark.parametrize(
    "text, form",
    [
        ("Ann works at Acme.", "en"),
        ("अन्ना दिल्ली में रहती है।", "hi-deva"),
        ("Anna Dilli mein rehti hai.", "hi-roman"),
        ("അന്ന പൂനയിൽ താമസിക്കുന്നു.", "ml-mlym"),
        ("Anna Poonayil aanu.", "ml-roman"),
        ("安在上海工作。", "zh"),
    ],
)
def test_the_form_of_a_line(text, form):
    assert nli_model.form_of(text) == form


def test_the_forms_are_the_six_of_the_plan():
    assert nli_model.FORMS == ("en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh")
    assert set(nli_model.GATE) == set(nli_model.FORMS)


# ---- the night seam and the CLI -----------------------------------------------------------


def test_the_night_pass_gets_no_model_without_a_download_and_closes_one_with(pinned, monkeypatch):
    from keepfold.night import nli, passes

    got = []
    monkeypatch.setattr(
        nli, "run", lambda app, until, now=None, model=None: got.append(model) or {}
    )
    passes._nli(None, 0.0)
    assert got == [None]

    class Held(nli_model.Model):
        closed = 0

        def close(self):
            Held.closed += 1
            super().close()

    monkeypatch.setattr(nli_model, "lazy", lambda: Held(nli_model.A, backend=lambda p: [1.0]))
    passes._nli(None, 0.0)
    assert isinstance(got[1], Held) and got[1].revision == nli_model.A.revision
    assert Held.closed == 1


def test_the_cli_downloads_and_status_says_so(pinned):
    s, data, _ = pinned
    r = CliRunner().invoke(app, ["model", "status"])
    assert "not downloaded, rules only" in r.output and "keepfold model download nli" in r.output
    assert "forms on: none" in r.output
    r = CliRunner().invoke(app, ["model", "download", "nli", "--force"])
    assert r.exit_code == 0, r.output
    assert "org/nli-test" in r.output and "MIT" in r.output
    assert "not used yet" in r.output  # no form is gated on, so the download says so
    assert nli_model.state(s) == "ready"
    r = CliRunner().invoke(app, ["model", "status"])
    assert f"disagreement model {s.repo}: ready" in r.output
    data["m.onnx"] = b"evil"
    r = CliRunner().invoke(app, ["model", "download", "nli", "--force"])
    assert r.exit_code == 1 and "did not match the expected file" in r.output
    assert nli_model.state(s) == "missing"


def test_the_cli_refuses_the_nli_download_while_no_form_is_gated_on(pinned):
    s, _, calls = pinned
    r = CliRunner().invoke(app, ["model", "download", "nli"])
    assert r.exit_code != 0 and "not used yet" in r.output and "--force" in r.output
    assert calls == [] and nli_model.state(s) == "missing"


def test_the_nli_download_needs_no_force_once_a_form_is_gated_on(pinned, monkeypatch):
    s, _, calls = pinned
    monkeypatch.setitem(nli_model.GATE, "en", True)
    r = CliRunner().invoke(app, ["model", "download", "nli"])
    assert r.exit_code == 0, r.output
    assert "not used yet" not in r.output
    assert len(calls) == 1 and nli_model.state(s) == "ready"


def test_the_cli_refuses_an_unknown_name():
    r = CliRunner().invoke(app, ["model", "download", "bogus"])
    assert r.exit_code != 0 and "Nothing to download called" in r.output
