"""SEARCH4c: search model presets (fast, meaning), one store per model, the active model and the
background build of a chosen one. Nothing is downloaded: the model loader is a fake that records
each load; the HOME is the temp `home` fixture."""

import contextlib
import io
import os
import shutil
import threading
import time
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
from conftest import FakeEmbed, note
from typer.testing import CliRunner

from keepfold import doctor, semantic, taint, vecstore
from keepfold.browse import items
from keepfold.browse import vectors as browse_vectors
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
REAL_LOAD = semantic.load_embedder  # before the autouse fixture wraps it
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
MEANING = semantic.PRESETS["meaning"]["model"]
GEMMA_DB = ".keepfold/vectors-embeddinggemma-2.db"
DIMS = {"fast": 4, "meaning": 6}  # unlike dims: a mixed-up store would not line up


class Model:
    """A fake fastembed model of one preset: FakeEmbed's axes, padded to the preset's dims."""
    loads: list = []  # (preset, download) per load
    seen: list = []  # (preset, text) per embedded text

    def __init__(self, preset, download=False):
        self.preset = preset
        Model.loads.append((preset, download))

    def embed(self, texts, batch_size=None):
        texts = list(texts)
        Model.seen += [(self.preset, t) for t in texts]
        v = FakeEmbed()(texts)
        return list(np.pad(v, ((0, 0), (0, DIMS[self.preset] - v.shape[1]))) + 0.01)


@pytest.fixture
def fake_models(monkeypatch):
    monkeypatch.setattr(Model, "loads", [])
    monkeypatch.setattr(Model, "seen", [])
    monkeypatch.setattr(semantic, "_OTHER", {})
    monkeypatch.setattr(semantic, "_load_model", lambda preset, download=False, threads=None:
                        Model(preset, download))
    monkeypatch.setattr(semantic, "_text_embedding", lambda download=False, threads=None:
                        Model("fast", download))
    monkeypatch.setattr(semantic, "load_embedder", REAL_LOAD)
    semantic.models_dir().mkdir(parents=True)
    return Model


def downloaded(*presets):
    for p in presets:
        (semantic.models_dir() / semantic.marker(p)).write_text("downloaded\n", encoding="utf-8")


@pytest.fixture
def root(tmp_path, home):
    """vault_mini with dated notes; the config points at it."""
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    for day in ("2026-01-05", "2026-11-25", "2025-06-01"):
        note(r, f"notes/day-{day}.md", f"title: Day {day}\ndate: {day}\n",
             f"# Day {day}\n\nA car motor note.")
    taint.write_config({"vault": str(r)})
    return r


def vault_index(root):
    v = Vault(root)
    return v, Index(v, Catalog.load(v))


def choose(preset):
    taint.write_config({"search_model": preset})


# ---- the table and the choice ------------------------------------------------------------------

def test_presets_name_their_model_size_ram_languages_and_licence():
    assert semantic.DEFAULT == "fast" and set(semantic.PRESETS) == {"fast", "meaning"}
    fast, meaning = semantic.PRESETS["fast"], semantic.PRESETS["meaning"]
    assert fast["model"] == semantic.MODEL and fast["query"] == semantic.QUERY_PREFIX
    assert (fast["dim"], meaning["dim"]) == (384, 768)
    assert meaning["model"] == "onnx-community/embeddinggemma-2-ONNX"
    assert meaning["query"] == "task: search result | query: "
    assert meaning["passage"] == "title: none | text: "
    for s in (fast, meaning):
        assert all(s[k] for k in ("size", "ram", "languages", "licence", "licence_url"))
    assert (fast["licence"], meaning["licence"]) == ("MIT", "Apache 2.0")


@pytest.mark.parametrize("value, want", [(None, "fast"), ("fast", "fast"),
                                         ("meaning", "meaning"), ("best", "fast"), (3, "fast"),
                                         (["meaning"], "fast")])
def test_the_choice_is_search_model_and_anything_else_is_fast(value, want):
    if value is not None:
        taint.write_config({"search_model": value})
    assert semantic.chosen() == want


def test_doctor_knows_the_config_key():
    taint._known_keys.cache_clear()
    assert "search_model" in taint._known_keys()


# ---- stores: one per model, never mixed --------------------------------------------------------

def test_the_fast_stores_keep_their_names_and_another_model_gets_its_own():
    for rel in (semantic.CACHE, browse_vectors.CACHE, items.CACHE):
        assert semantic.store_rel(rel) == semantic.store_rel(rel, semantic.MODEL) == rel
    assert semantic.store_rel(semantic.CACHE, MEANING) == GEMMA_DB
    assert semantic.store_rel(items.CACHE, MEANING) == \
        ".keepfold/browse/vectors-items-embeddinggemma-2.db"


def rows(root, model=semantic.MODEL):
    return {i: (e[0], e[3].tobytes()) for i, e in semantic._read(root, model).items()}


def test_each_model_writes_its_own_store_and_never_the_others(root):
    v, idx = vault_index(root)
    semantic.vectors(idx, FakeEmbed(), 4)
    before = rows(root)
    meaning = FakeEmbed()
    meaning.model = MEANING
    semantic.vectors(idx, meaning, 4)
    assert rows(root) == before  # the fast store as it was
    assert rows(root, MEANING).keys() == before.keys()
    for rel, model in ((semantic.CACHE, semantic.MODEL), (GEMMA_DB, MEANING)):
        with closing(vecstore.connect(root / rel, create=False)) as con:
            assert vecstore.get_meta(con, "settings")["model"] == model
    # a forget's prune reaches every model's store
    (root / "notes" / "day-2026-01-05.md").unlink()
    assert semantic.prune(v) == 2
    assert all("day-2026-01-05" not in semantic._read(root, m) for m in (semantic.MODEL, MEANING))


def test_a_wrapper_without_its_model_is_told_by_its_dims():
    def wrapped(texts):
        return texts
    assert semantic.model_of(wrapped, 768) == MEANING
    assert semantic.model_of(wrapped, 384) == semantic.model_of(wrapped, 4) == semantic.MODEL


def test_a_settings_change_drops_the_complete_mark(tmp_path):
    with closing(vecstore.connect(tmp_path / "v.db")) as con:
        vecstore.prepare(con, {"model": "a"})
        with vecstore.tx(con):
            vecstore.set_meta(con, "complete", True)
        vecstore.prepare(con, {"model": "a"})
        assert vecstore.get_meta(con, "complete") is True
        vecstore.prepare(con, {"model": "b"})
        assert vecstore.get_meta(con, "complete") is None


# ---- the active model ---------------------------------------------------------------------------

def test_the_chosen_model_serves_only_once_downloaded_and_built(root, fake_models):
    v, _ = vault_index(root)
    assert semantic.active(root) == "fast"  # nothing downloaded: keyword only, as before
    downloaded("fast")
    choose("meaning")
    assert semantic.active(root) == "fast"  # chosen, not downloaded: search unchanged
    assert not doctor.search_model_ready("meaning") and doctor.search_model_ready()
    downloaded("meaning")
    assert semantic.active(root) == "fast"  # downloaded, its stores not built
    assert semantic.load_embedder().preset == "fast"
    out = semantic.build(v, "meaning")
    assert out["complete"] and out["pages"] == len(semantic._pages(vault_index(root)[1]))
    assert semantic.active(root) == semantic.active() == "meaning"  # the next call: no restart
    assert semantic.active_model(root) == MEANING
    assert doctor.search_model_ready()
    choose("fast")
    assert semantic.active(root) == "fast"  # back at once: its store is still there
    (semantic.models_dir() / semantic.MARKER).unlink()
    assert semantic.active(root) == "meaning"  # fast gone: the complete one serves


def test_queries_embed_with_the_active_model_and_its_prefixes(root, fake_models):
    v, idx = vault_index(root)
    downloaded("fast", "meaning")
    choose("meaning")
    embed = semantic.load_embedder()
    assert embed.preset == "fast"
    semantic.recall(idx, "car", embed)
    asked = [(p, t) for p, t in Model.seen if "car" == t[-3:] and "\n" not in t]
    assert asked == [("fast", semantic.QUERY_PREFIX + "car")]
    assert not (root / GEMMA_DB).exists()  # a query never builds the chosen store
    semantic.build(v, "meaning")
    Model.seen.clear()
    embed = semantic.load_embedder()
    assert embed.preset == "meaning" and semantic._embedder is embed
    hits = semantic.recall(idx, "car", embed)
    assert hits and {p for p, _ in Model.seen} == {"meaning"}
    assert ("meaning", "task: search result | query: car") in Model.seen
    held = semantic._MEM[semantic._mem_key(idx.vault.root, MEANING)]
    assert held[2][3].shape[1] == DIMS["meaning"]


def test_the_build_goes_newest_first_saves_each_batch_and_resumes(root, fake_models,
                                                                  monkeypatch):
    old = 1_577_836_800  # 2020-01-01: the undated pages' files, older than every dated note
    for p in root.rglob("*.md"):
        os.utime(p, (old, old))
    v, idx = vault_index(root)
    downloaded("fast", "meaning")
    monkeypatch.setattr(semantic, "BATCH", 1)
    real, calls, stop = semantic._embed, [], [4]

    def stop_at_the_fourth(embed, texts):
        if texts != ["keepfold"]:
            calls.append(texts[0].split("\n", 1)[0])
            if len(calls) == stop[0]:
                raise KeyboardInterrupt  # the PC shuts down mid-build
        return real(embed, texts)
    monkeypatch.setattr(semantic, "_embed", stop_at_the_fourth)
    with pytest.raises(KeyboardInterrupt):
        semantic.build(v, "meaning")
    assert calls[:3] == ["Day 2026-11-25", "Acme OA", "Day 2026-01-05"]  # Acme: 2026-11-20
    semantic._MEM.clear()  # a new process
    saved = semantic._read(root, MEANING)
    assert len(saved) == 3 and not semantic.complete("meaning", root)
    calls.clear()
    stop[0] = 0
    semantic.build(v, "meaning")
    assert not {"Day 2026-11-25", "Acme OA", "Day 2026-01-05"} & set(calls) and calls
    assert semantic.complete("meaning", root)
    assert len(semantic._read(root, MEANING)) == len(semantic._pages(idx))


def test_no_download_from_a_tool_call_or_the_app_start(root, fake_models):
    from keepfold import mcp_server

    choose("meaning")
    mcp_server._warm_embedder()  # the server's start
    semantic.load_embedder()
    assert semantic.embedder_for("meaning") is not None  # its loader runs local-only
    assert Model.loads and all(not d for _, d in Model.loads)


def test_progress_counts_the_chosen_models_build(root, fake_models):
    v, idx = vault_index(root)
    downloaded("meaning")
    g = semantic.progress(v, "meaning")
    n = len(semantic._pages(idx))
    assert g == {"pages": (0, n), "browse": (0, 0), "items": (0, 0), "complete": False}
    semantic.build(v, "meaning")
    assert semantic.progress(v, "meaning")["pages"] == (n, n)


# ---- the fast paths stay as they were -----------------------------------------------------------

def test_fast_readiness_is_as_before_and_another_models_files_do_not_count():
    d = semantic.models_dir()
    d.mkdir(parents=True)
    (d / "models--onnx-community--embeddinggemma-2-ONNX").mkdir()
    downloaded("meaning")
    assert not doctor.search_model_ready("fast")
    (d / "models--Qdrant--bge-small-en-v1.5-onnx-Q" / "x.incomplete").parent.mkdir()
    assert doctor.search_model_ready("fast")  # an older download, no marker
    (d / "models--Qdrant--bge-small-en-v1.5-onnx-Q" / "x.incomplete").write_text("")
    assert not doctor.search_model_ready("fast")


def test_a_fake_embedder_is_returned_as_it_is(monkeypatch):
    fake = FakeEmbed()
    monkeypatch.setattr(semantic, "_embedder", fake)
    monkeypatch.setattr(semantic, "load_embedder", REAL_LOAD)
    choose("meaning")
    assert semantic.load_embedder() is fake


# ---- the commands -------------------------------------------------------------------------------

def test_model_use_writes_the_choice_and_warns_under_8_gb(root, fake_models, monkeypatch):
    from keepfold.app import wizard

    monkeypatch.setattr(wizard, "_ram_gb", lambda: 4.0)
    r = CliRunner().invoke(app, ["model", "use", "meaning"])
    assert r.exit_code == 0, r.output
    assert taint.config()["search_model"] == "meaning"
    assert "warning: this computer has 4 GB of memory" in r.output
    assert "not downloaded yet: run `keepfold model download`" in r.output
    assert "search keeps using fast" in r.output
    monkeypatch.setattr(wizard, "_ram_gb", lambda: 16.0)
    downloaded("fast")
    r = CliRunner().invoke(app, ["model", "use", "fast"])
    assert r.exit_code == 0 and "warning" not in r.output and "search uses fast now" in r.output
    r = CliRunner().invoke(app, ["model", "use", "huge"])
    assert r.exit_code != 0 and taint.config()["search_model"] == "fast"


def test_model_status_says_chosen_in_use_and_how_far_the_build_is(root, fake_models):
    downloaded("fast", "meaning")
    choose("meaning")
    r = CliRunner().invoke(app, ["model", "status"])
    assert r.exit_code == 0, r.output
    assert "search model: meaning chosen, fast in use" in r.output
    n = len(semantic._pages(vault_index(root)[1]))
    assert f"meaning index: 0 of {n} pages, 0 of 0 browse pages, 0 of 0 visit items" in r.output


def test_model_build_builds_the_chosen_one_after_the_active_one(root, fake_models, monkeypatch):
    monkeypatch.setattr(semantic, "ARENA", False)  # the command sets it for its own process
    downloaded("fast", "meaning")
    choose("meaning")
    r = CliRunner().invoke(app, ["model", "build"])
    assert r.exit_code == 0, r.output
    assert "search keeps using fast until it is complete" in r.output
    assert (root / semantic.CACHE).is_file() and semantic.complete("meaning", root)
    assert semantic.active(root) == "meaning"


def test_model_download_of_meaning_names_its_licence_first(root, fake_models, monkeypatch):
    import sys

    from keepfold import _proc
    monkeypatch.setattr(_proc.urllib.request, "getproxies", lambda: {})
    monkeypatch.setitem(sys.modules, "truststore", None)
    monkeypatch.setenv("HF_HUB_DISABLE_TELEMETRY", "1")  # the download sets it: restored after
    r = CliRunner().invoke(app, ["model", "download", "--preset", "meaning"])
    assert r.exit_code == 0, r.output
    first = r.output.splitlines()[0]
    assert "Apache 2.0 (https://ai.google.dev/gemma/docs/gemma_4_license)" in first
    assert "about 200 MB" in first
    assert ("meaning", True) in Model.loads and semantic.downloaded("meaning")
    assert "run `keepfold model use meaning`" in r.output  # fast is still the choice
    assert not (root / GEMMA_DB).exists()


def test_model_prune_lists_then_deletes_only_what_is_not_chosen_or_in_use(root, fake_models):
    v, idx = vault_index(root)
    semantic.vectors(idx, FakeEmbed(), 4)  # the fast store
    downloaded("fast", "meaning")
    gemma = semantic.models_dir() / "models--onnx-community--embeddinggemma-2-ONNX"
    gemma.mkdir()
    (gemma / "model.onnx").write_bytes(b"x" * 2**20)
    choose("meaning")
    r = CliRunner().invoke(app, ["model", "prune", "--yes"])
    assert r.exit_code == 0 and "nothing to prune" in r.output  # chosen, and fast in use
    semantic.build(v, "meaning")
    choose("fast")
    r = CliRunner().invoke(app, ["model", "prune"])
    assert r.exit_code == 0 and "run again with --yes" in r.output and gemma.is_dir()
    assert str(root / GEMMA_DB) in r.output and str(gemma) in r.output
    r = CliRunner().invoke(app, ["model", "prune", "--yes"])
    assert r.exit_code == 0 and "freed 1 MB" in r.output, r.output
    assert not gemma.exists() and not semantic.downloaded("meaning")
    assert not [p for p in root.rglob("*embeddinggemma-2.db*")]
    assert (root / semantic.CACHE).is_file() and semantic.downloaded("fast")
    assert taint.config()["search_model"] == "fast"


def test_a_served_vault_uses_its_own_complete_model_not_the_configs(root, tmp_path, fake_models):
    """The config points at vault A (`root`, its meaning stores complete); a server or a recall
    over vault B, whose meaning store is only partly built, embeds with fast for B."""
    from keepfold import mcp_server

    b = tmp_path / "b"
    shutil.copytree(FIXTURE, b)
    va, _ = vault_index(root)
    _, idx_b = vault_index(b)
    downloaded("fast", "meaning")
    choose("meaning")
    semantic.build(va, "meaning")
    semantic.vectors(idx_b, semantic.embedder_for("meaning"), DIMS["meaning"])  # a partial one
    assert (b / GEMMA_DB).exists() and not semantic.complete("meaning", b)
    assert semantic.load_embedder().preset == "meaning"  # no vault named: the config's, A
    assert semantic.active(b) == "fast" and semantic.embedder_at(b).preset == "fast"
    Model.seen.clear()
    semantic.search(idx_b, "car", rerank=False)  # keepfold_recall's path
    assert ("fast", semantic.QUERY_PREFIX + "car") in Model.seen
    assert not [t for _, t in Model.seen if t.endswith("query: car")]
    mcp_server._warm_embedder(b)  # `keepfold mcp --vault B`'s warm-up
    assert semantic._embedder.preset == "fast"
    with semantic.serving(b):
        assert semantic.load_embedder().preset == "fast"
    assert semantic.embedder_at(root).preset == "meaning"


# ---- the app's Setup card and the reranker (SEARCH4d) ------------------------------------------

class CliProc:
    """What the app's job starts (`keepfold model download --preset P --vault V`), run here with
    the fake models; Cancel (`terminate`) stops it where `hold` waits."""

    def __init__(self, args):
        self.args, self.stdout, self.rc = args, self, None
        self.stopped = threading.Event()

    def read1(self, n):
        if self.rc is not None:
            return b""
        from keepfold import cli
        a, said = self.args, io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            try:
                cli.model_download(vault=Path(a[a.index("--vault") + 1]),
                                   preset=a[a.index("--preset") + 1])
                self.rc = 0
            except Exception:  # noqa: BLE001  (typer.Exit, or stopped by `terminate`)
                self.rc = 1
        return said.getvalue().encode() or b"\n"

    def wait(self):
        return 1 if self.stopped.is_set() else self.rc

    def terminate(self):
        self.stopped.set()


@pytest.fixture
def app_job(root, fake_models, monkeypatch):
    """The app on `root` with no runner probe; the job's process is a CliProc (`procs`)."""
    import sys

    from keepfold import _proc, localllm
    from keepfold.app import actions, server, targets

    def no_runner(*a, **k):
        raise OSError("no runner in tests")

    monkeypatch.setattr(localllm, "_request", no_runner)
    monkeypatch.setattr(localllm, "_lms_exe", lambda cfg: None)
    monkeypatch.setattr(targets, "_which", lambda c: None)
    monkeypatch.setattr(_proc.urllib.request, "getproxies", lambda: {})
    monkeypatch.setitem(sys.modules, "truststore", None)
    monkeypatch.setenv("HF_HUB_DISABLE_TELEMETRY", "1")
    procs = []
    monkeypatch.setattr(actions, "_popen", lambda args, **k: (procs.append(CliProc(args)),
                                                               procs[-1])[1])
    (root / ".keepfold").mkdir(exist_ok=True)
    a = server.App(root)
    a.procs = procs
    return a


def until(fn, s=20.0):
    end = time.monotonic() + s
    while time.monotonic() < end:
        if fn():
            return
        time.sleep(0.05)
    raise AssertionError("never happened")


def hold(monkeypatch, app_job):
    """semantic.build waits for `go` (then builds), or stops when the job is cancelled."""
    go, real = threading.Event(), semantic.build

    def build(v, p=None, say=None):
        while not go.wait(0.05):
            if app_job.procs and app_job.procs[-1].stopped.is_set():
                raise RuntimeError("stopped")
        return real(v, p, say)
    monkeypatch.setattr(semantic, "build", build)
    return go


def card(app_job):
    return app_job.setup()["embed"]


def test_setup_card_shows_both_models_their_sizes_and_the_one_in_use(app_job, monkeypatch):
    from keepfold.app import wizard

    monkeypatch.setattr(wizard, "_ram_gb", lambda: 4.0)
    e = card(app_job)
    assert [(p["id"], p["name"], p["size"], p["ram"]) for p in e["presets"]] == [
        ("fast", "Fast", "about 65 MB", "about 0.5 GB"),
        ("meaning", "Best for meaning", "about 200 MB", "about 2 GB")]
    assert e["presets"][1]["licence_url"] == semantic.PRESETS["meaning"]["licence_url"]
    assert (e["in_use"], e["line"], e["busy"], e["ram_gb"]) == (None, None, False, 4.0)
    downloaded("fast")
    assert card(app_job)["in_use"] == "fast"
    with pytest.raises(ValueError):
        app_job.setup_embed({"preset": "huge"})
    assert app_job.jobs.cur is None


def test_use_this_model_writes_the_choice_downloads_builds_then_switches(app_job, monkeypatch):
    downloaded("fast")
    go = hold(monkeypatch, app_job)
    app_job.setup_embed({"preset": "meaning"})
    assert app_job.jobs.cur.cancellable
    until(lambda: semantic.downloaded("meaning"))
    assert taint.config()["search_model"] == "meaning"  # as `keepfold model use meaning`
    assert app_job.procs[0].args[1:5] == ["model", "download", "--preset", "meaning"]
    n = len(semantic._pages(vault_index(app_job.root)[1]))
    e = card(app_job)
    assert e["busy"] and e["in_use"] == "fast" and semantic.active(app_job.root) == "fast"
    assert e["line"] == (f"Building its index: 0 of {n} pages. Search keeps using Fast until it "
                         "is done.")
    go.set()
    until(lambda: not app_job.jobs.cur.running)
    assert app_job.jobs.cur.result["ok"], app_job.jobs.cur.view()
    assert semantic.active(app_job.root) == "meaning"
    e = card(app_job)
    assert (e["line"], e["in_use"], e["busy"]) == ("Ready. Search now uses Best for meaning.",
                                                  "meaning", False)


def test_cancel_leaves_search_on_its_model_and_the_card_on_the_choices(app_job, monkeypatch):
    downloaded("fast")
    hold(monkeypatch, app_job)
    app_job.setup_embed({"preset": "meaning"})
    until(lambda: semantic.downloaded("meaning"))
    app_job.jobs.cur.cancel()
    until(lambda: not app_job.jobs.cur.running)
    assert app_job.jobs.cur.result["cancelled"]
    assert semantic.active(app_job.root) == "fast" and semantic.chosen() == "fast"
    e = card(app_job)
    assert (e["line"], e["busy"], e["in_use"], e["retry"]) == (None, False, "fast", None)


def test_a_failed_download_says_why_and_offers_try_again(app_job, monkeypatch):
    downloaded("fast")

    def fail(preset, download=False):
        raise ConnectionError("[Errno 11001] getaddrinfo failed")
    monkeypatch.setattr(semantic, "embedder_for", fail)
    app_job.setup_embed({"preset": "meaning"})
    until(lambda: not app_job.jobs.cur.running)
    e = card(app_job)
    assert e["line"].startswith("It stopped: Could not reach huggingface.co"), e["line"]
    assert e["line"].endswith(". Search keeps using Fast.") and e["retry"] == "meaning"
    assert semantic.chosen() == "fast"  # the old choice is back


@pytest.mark.parametrize("on", [False, True])
def test_the_reranker_downloads_only_when_rerank_is_on(root, fake_models, monkeypatch, on):
    """`keepfold model download` (the app's job runs the same command)."""
    import sys

    from keepfold import _proc
    monkeypatch.setattr(_proc.urllib.request, "getproxies", lambda: {})
    monkeypatch.setitem(sys.modules, "truststore", None)
    monkeypatch.setenv("HF_HUB_DISABLE_TELEMETRY", "1")
    fetched = []
    monkeypatch.setattr(semantic, "load_reranker", lambda download=False, config=True:
                        fetched.append(download))
    taint.write_config({"rerank": on})
    r = CliRunner().invoke(app, ["model", "download"])
    assert r.exit_code == 0, r.output
    assert fetched == ([True] if on else [])
    said = next(x for x in r.output.splitlines() if x.startswith("reranker "))
    assert ("downloading if missing" if on else "skipped (off") in said


def test_the_apps_fast_job_never_fetches_the_reranker_while_it_is_off(app_job, monkeypatch):
    fetched = []
    monkeypatch.setattr(semantic, "load_reranker", lambda download=False, config=True:
                        fetched.append(download))
    app_job.setup_embed({"preset": "fast"})
    until(lambda: not app_job.jobs.cur.running)
    assert app_job.jobs.cur.result["ok"] and semantic.downloaded("fast")
    assert True not in fetched
    assert card(app_job)["line"] == "Ready. Search now uses Fast."


def test_status_names_the_model_in_use_and_the_one_building(app_job):
    from keepfold.app import status

    root = app_job.root
    downloaded("fast")
    row = next(r for r in status.rows(root) if r["id"] == "embed")
    assert row["value"] == "downloaded, Fast in use" and "building" not in row["detail"]
    downloaded("meaning")
    choose("meaning")
    row = next(r for r in status.rows(root) if r["id"] == "embed")
    assert row["value"] == "downloaded, Fast in use"
    assert row["detail"].endswith(" Best for meaning is building its index.")
