"""A first read of the Status board while the start-up warm-up still runs answers at once: the
slow probes (LM Studio, Ollama, the sync scan) show "Checking" and the warm-up fills their kept
answers, so the second read has the real rows."""

import threading
import time

import pytest
from _app_helpers import app as app
from _app_helpers import call as call
from _app_helpers import vault as vault

from keepfold.app import status
from keepfold.app.status import cache

pytestmark = pytest.mark.usefixtures("home")

REAL_KEPT = cache.kept  # before conftest's fixture makes every probe fresh


@pytest.fixture(autouse=True)
def _real_cache(monkeypatch):
    monkeypatch.setattr(status, "kept", REAL_KEPT)
    status.forget()
    yield
    status.forget()


def test_a_slow_probe_with_no_kept_answer_is_not_run_while_peeking():
    ran = []
    with cache.peeking(), pytest.raises(cache.Checking):
        cache.kept("k", lambda: ran.append(1), slow=True)
    assert ran == []
    assert cache.kept("k", lambda: ran.append(1) or "fresh", slow=True) == "fresh"  # not peeking
    with cache.peeking():  # now it is kept: a peek reads it
        assert cache.kept("k", lambda: ran.append(1), slow=True) == "fresh"
    assert ran == [1]


def test_a_probe_not_marked_slow_still_runs_while_peeking():
    with cache.peeking():
        assert cache.kept("k", lambda: 5) == 5


def test_peeking_ends_with_its_block():
    with cache.peeking():
        pass
    assert cache.kept("k", lambda: 7, slow=True) == 7


def test_the_local_model_row_says_checking_while_peeking(monkeypatch):
    asked = []
    monkeypatch.setattr(status, "ollama_models", lambda: asked.append(1) or [])
    monkeypatch.setattr(status, "lms_path", lambda: asked.append(2))
    with cache.peeking():
        rows = status.rows(None)
    (row,) = [r for r in rows if r["id"] == "llm"]
    assert row["word"] == "Checking" and row["state"] == "off"
    assert asked == []
    assert [r["id"] for r in rows if r["id"] != "llm"]  # the other rows are all there


def test_the_first_read_during_the_warm_up_answers_at_once(app, monkeypatch):
    """The old behaviour joined the warm-up: a first read waited ~4 s for every probe."""
    release = threading.Event()
    asked = []

    def ollama():
        asked.append(1)
        release.wait(5)
        return []

    monkeypatch.setattr(status, "ollama_models", ollama)
    app.warm_status()
    deadline = time.monotonic() + 5
    while not asked and time.monotonic() < deadline:
        time.sleep(0.02)  # the warm-up is inside its Ollama probe
    t0 = time.monotonic()
    st, body, _, _ = call(app, "GET", "/api/status")
    assert st == 200 and time.monotonic() - t0 < 2
    llm = next(r for r in body["rows"] if r["id"] == "llm")
    assert llm["word"] == "Checking"
    release.set()
    app.warming.join()
    after = call(app, "GET", "/api/status")[1]
    assert "word" not in next(r for r in after["rows"] if r["id"] == "llm")
    assert asked == [1]  # asked once, by the warm-up


def test_copy_details_is_kept_like_the_other_probes(app, monkeypatch):
    """The doctor behind it runs subprocesses (~1.5 s): a second ask answers from the keep and an
    action (`status.forget`) makes the next one fresh."""
    from keepfold.app import diagnostics

    built = []
    monkeypatch.setattr(diagnostics, "bundle", lambda root: built.append(1) or "report text")
    for _ in range(2):
        assert call(app, "GET", "/api/status/report")[1] == {"text": "report text"}
    assert built == [1]
    status.forget()
    call(app, "GET", "/api/status/report")
    assert built == [1, 1]
