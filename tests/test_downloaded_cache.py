"""`presets.downloaded` keeps the answer of the unmarked-install folder walk (an older fast
download with no `.complete` marker) while the models folder is unchanged and has settled; a
download or a removal that ends in this process, or an entry added to or removed from the folder,
flips it. A marker is always one stat."""

import os
import shutil
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from keepfold import semantic
from keepfold.cli import app
from keepfold.semantic import model_load, presets

pytestmark = pytest.mark.usefixtures("home")

OLD = "models--Qdrant--bge-small-en-v1.5-onnx-Q"


@pytest.fixture
def walks(monkeypatch):
    """The folder walks `downloaded` does (it counts the calls of `_unmarked_whole`)."""
    seen = []
    real = presets._unmarked_whole
    monkeypatch.setattr(presets, "_unmarked_whole", lambda d: seen.append(d) or real(d))
    presets._UNMARKED.clear()
    return seen


def _old_install():
    d = presets.models_dir()
    (d / OLD / "blobs").mkdir(parents=True)
    (d / OLD / "blobs" / "model.onnx").write_text("x")
    return d


def _age(d, hours=1, extra=0):
    t = time.time_ns() - hours * 3600 * 10**9 - extra
    os.utime(d, ns=(t, t))


def test_the_walk_is_kept_while_the_folder_is_unchanged(walks):
    d = _old_install()
    _age(d)
    assert [semantic.downloaded("fast") for _ in range(4)] == [True] * 4
    assert len(walks) == 1


def test_a_folder_changed_this_second_is_read_every_time(walks):
    _old_install()  # its mtime is now: same-tick edits could hide behind a coarse timestamp
    assert semantic.downloaded("fast") and semantic.downloaded("fast")
    assert len(walks) == 2


def test_forget_flips_a_download_that_ends_in_this_process(walks):
    d = _old_install()
    _age(d)
    assert semantic.downloaded("fast")
    # a half-written file deep in the cache does not touch the folder's own mtime
    mtime = d.stat().st_mtime_ns
    (d / OLD / "blobs" / "model.onnx.incomplete").write_text("x")
    os.utime(d, ns=(mtime, mtime))
    assert semantic.downloaded("fast")  # the cached answer
    semantic.forget_downloaded()
    assert not semantic.downloaded("fast") and len(walks) == 2


def test_an_entry_added_or_removed_flips_it_without_a_forget(walks):
    d = _old_install()
    _age(d)
    assert semantic.downloaded("fast")
    shutil.rmtree(d / OLD)  # a removal: the folder's mtime moves
    _age(d, extra=10**9)  # settled again, at another time than before
    assert not semantic.downloaded("fast") and len(walks) == 2


def test_a_marker_is_never_cached_and_seal_forgets_the_cache(walks, monkeypatch):
    d = presets.models_dir()
    d.mkdir(parents=True)
    _age(d)
    assert not semantic.downloaded("fast")  # empty folder, cached
    monkeypatch.setattr(model_load, "verify", lambda preset: None)
    semantic.seal("fast")
    assert semantic.downloaded("fast") and presets._UNMARKED == {}
    (d / presets.marker("fast")).unlink()  # the marker's removal
    assert not semantic.downloaded("fast")


def test_each_home_has_its_own_answer(walks, tmp_path, monkeypatch):
    d = _old_install()
    _age(d)
    assert semantic.downloaded("fast")
    other = tmp_path / "other"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: other))
    (other / ".keepfold" / "models").mkdir(parents=True)
    _age(other / ".keepfold" / "models")
    assert not semantic.downloaded("fast")


def test_model_prune_and_the_download_forget_the_cache(walks):
    d = presets.models_dir()
    d.mkdir(parents=True)
    (d / presets.marker("meaning")).write_text("downloaded\n")
    presets._UNMARKED[d] = (1, True)
    r = CliRunner().invoke(app, ["model", "prune", "--yes"])
    assert r.exit_code == 0 and not (d / presets.marker("meaning")).exists()
    assert presets._UNMARKED == {}
