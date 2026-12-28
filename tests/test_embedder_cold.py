"""the embedder's cold start. No model, no network: a stub stands in for the session."""

import json
import subprocess
import sys

import numpy as np
import pytest
from tokenizers import Tokenizer, models, pre_tokenizers

from keepfold import semantic


def test_importing_semantic_loads_no_model_stack():
    code = (
        "import sys, keepfold.semantic\n"
        "print(sorted({'onnxruntime', 'fastembed', 'tokenizers'} & set(sys.modules)))"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.stdout.strip() == "[]", r.stderr


def test_session_options_default_to_all_no_arena(monkeypatch):
    monkeypatch.setattr(semantic, "ARENA", False)
    import onnxruntime as ort

    so = semantic.session_options()
    assert so.graph_optimization_level == ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    assert so.enable_cpu_mem_arena is False


def test_session_options_threads_and_level(monkeypatch):
    import onnxruntime as ort

    monkeypatch.setattr(semantic, "ORT_LEVEL", "ORT_ENABLE_EXTENDED")
    monkeypatch.setattr(semantic, "ARENA", True)
    so = semantic.session_options(3)
    assert so.graph_optimization_level == ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
    assert so.intra_op_num_threads == so.inter_op_num_threads == 3
    assert so.enable_cpu_mem_arena is True


@pytest.fixture
def pinned_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic, "models_dir", lambda: tmp_path)
    s = semantic.PRESETS["fast"]
    monkeypatch.setitem(s, "bytes", dict.fromkeys(s["sha256"], 1))  # fake files are 1 byte
    d = tmp_path / semantic._folder(s["hf"]) / "snapshots" / s["revision"]
    d.mkdir(parents=True)
    return d


def test_a_pinned_file_of_the_wrong_size_counts_as_not_installed(pinned_dir, tmp_path, monkeypatch):
    for n in semantic.PRESETS["fast"]["sha256"]:
        (pinned_dir / n).write_bytes(b"x")
    (tmp_path / semantic.MARKER).write_text("{}")
    assert semantic._fast_folder() == pinned_dir  # sizes match: the light path is chosen
    assert semantic.downloaded("fast")
    assert semantic.changed("fast") == []
    (pinned_dir / "tokenizer_config.json").write_bytes(b"xx")  # a stale copy
    assert semantic.changed("fast") == ["tokenizer_config.json"]
    assert semantic._fast_folder() is None
    assert not semantic.downloaded("fast")
    monkeypatch.setattr(semantic, "_load_model", lambda *a, **k: pytest.fail("loaded"))
    assert semantic.embedder_for("fast") is None  # never raises mid-search
    from keepfold import doctor

    status, _, detail, fix = doctor.check_search_model()
    assert status == "WARN" and "changed" in detail and "keepfold model download" in fix


def test_fast_folder_needs_every_pinned_file(pinned_dir):
    assert semantic._fast_folder() is None
    names = list(semantic.PRESETS["fast"]["sha256"])
    for n in names[:-1]:
        (pinned_dir / n).write_bytes(b"x")
    assert semantic._fast_folder() is None
    (pinned_dir / names[-1]).write_bytes(b"x")
    assert semantic._fast_folder() == pinned_dir


def test_text_embedding_routes(pinned_dir, monkeypatch):
    for n in semantic.PRESETS["fast"]["sha256"]:
        (pinned_dir / n).write_bytes(b"x")
    made = []
    monkeypatch.setattr(semantic, "_Light", lambda folder, threads: made.append(("light", threads)))

    class Fast:
        def __init__(self, *a, **k):
            made.append(("fastembed", k["local_files_only"]))

    monkeypatch.setitem(sys.modules, "fastembed", type(sys)("fastembed"))
    sys.modules["fastembed"].TextEmbedding = Fast
    semantic._text_embedding(threads=2)
    semantic._text_embedding(download=True)
    monkeypatch.setattr(semantic, "LIGHT", False)
    semantic._text_embedding()
    assert made == [("light", 2), ("fastembed", False), ("fastembed", True)]


def test_an_unpinned_download_falls_back_to_fastembed(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic, "models_dir", lambda: tmp_path)
    got = []

    class Fast:
        def __init__(self, *a, **k):
            got.append(1)

    monkeypatch.setitem(sys.modules, "fastembed", type(sys)("fastembed"))
    sys.modules["fastembed"].TextEmbedding = Fast
    semantic._text_embedding()
    assert got == [1]


class _Session:
    """Echoes a last hidden state whose CLS row is the first token id, so pooling shows."""

    seen: list = []

    def __init__(self, path, providers=None, sess_options=None):
        _Session.seen.append((path, providers, sess_options))

    def get_inputs(self):
        return [
            type("I", (), {"name": n}) for n in ("input_ids", "attention_mask", "token_type_ids")
        ]

    def run(self, names, feed):
        ids = feed["input_ids"].astype(np.float32)
        assert feed["attention_mask"].shape == ids.shape == feed["token_type_ids"].shape
        h = np.stack([ids, np.ones_like(ids), np.full_like(ids, 2)], axis=-1)  # (b, t, 3)
        return [h]


@pytest.fixture
def light(tmp_path, monkeypatch):
    vocab = {"[PAD]": 0, "[UNK]": 1, "[CLS]": 2, "[SEP]": 3, "a": 4, "b": 5, "c": 6}
    tok = Tokenizer(models.WordLevel(vocab, unk_token="[UNK]"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.save(str(tmp_path / "tokenizer.json"))
    (tmp_path / "tokenizer_config.json").write_text(
        json.dumps({"model_max_length": 3, "pad_token": "[PAD]"}), "utf-8"
    )
    (tmp_path / "special_tokens_map.json").write_text(
        json.dumps({"pad_token": "[PAD]", "unk_token": "[UNK]"}), "utf-8"
    )
    import onnxruntime as ort

    monkeypatch.setattr(ort, "InferenceSession", _Session)
    return semantic._Light(tmp_path, threads=2)


def test_light_pads_truncates_and_normalises(light):
    out = np.asarray(list(light.embed(["a b c a b", "c"], batch_size=1)))
    assert out.shape == (2, 3) and out.dtype == np.float32
    assert np.allclose(np.linalg.norm(out, axis=1), 1.0, atol=1e-6)
    # CLS row = (first id, 1, 2): "a b c a b" -> id 4, "c" -> id 6
    assert np.allclose(out[0] * np.linalg.norm([4, 1, 2]), [4, 1, 2], atol=1e-5)
    assert np.allclose(out[1] * np.linalg.norm([6, 1, 2]), [6, 1, 2], atol=1e-5)
    assert list(light.embed("a")) and len(list(light.embed([]))) == 0


def test_light_session_gets_the_options_and_cpu_only(light):
    path, providers, so = _Session.seen[-1]
    assert path.endswith("model_optimized.onnx") and providers == ["CPUExecutionProvider"]
    assert so.intra_op_num_threads == 2


def test_a_light_failure_falls_back_to_fastembed(pinned_dir, monkeypatch):
    for n in semantic.PRESETS["fast"]["sha256"]:
        (pinned_dir / n).write_bytes(b"x")  # not a tokenizer: _Light raises

    class Fast:
        def __init__(self, *a, **k):
            pass

    monkeypatch.setitem(sys.modules, "fastembed", type(sys)("fastembed"))
    sys.modules["fastembed"].TextEmbedding = Fast
    assert isinstance(semantic._text_embedding(), Fast)


def test_default_providers_are_the_cpu_list_and_fastembed_gets_no_kwarg(monkeypatch, tmp_path):
    """T4: with the default PROVIDERS today's fastembed call is unchanged, for both models."""
    assert semantic.PROVIDERS == ["CPUExecutionProvider"]
    monkeypatch.setattr(semantic, "models_dir", lambda: tmp_path)
    got = []

    class Fast:
        def __init__(self, *a, **k):
            got.append(k)

    monkeypatch.setitem(sys.modules, "fastembed", type(sys)("fastembed"))
    sys.modules["fastembed"].TextEmbedding = Fast
    semantic._text_embedding()
    assert "providers" not in got[-1]
    monkeypatch.setattr(semantic, "PROVIDERS", ["CUDAExecutionProvider", "CPUExecutionProvider"])
    semantic._text_embedding()
    assert got[-1]["providers"] == ["CUDAExecutionProvider", "CPUExecutionProvider"]


def test_light_session_takes_the_providers_list(light, monkeypatch, tmp_path):
    monkeypatch.setattr(semantic, "PROVIDERS", ["CUDAExecutionProvider", "CPUExecutionProvider"])
    semantic._Light(tmp_path, threads=2)
    assert _Session.seen[-1][1] == ["CUDAExecutionProvider", "CPUExecutionProvider"]
